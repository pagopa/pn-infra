"""Offline contract of the SEND audit archive (requires cfn-lint's YAML decoder)."""
import itertools
import json
import os
import subprocess
import unittest
from pathlib import Path

from cfnlint.decode import decode

ROOT = Path(__file__).resolve().parents[2]


def template(relative):
    result, errors = decode(str(ROOT / relative))
    assert not errors, errors
    return result


CHILD = template("fragments/audit-log-archive.yaml")
PARENT = template("pn-infra-storage.yaml")
RES = CHILD["Resources"]


def evaluate(expr, args):
    if not isinstance(expr, dict):
        return expr
    op, value = next(iter(expr.items()))
    if op == "Ref":
        return args[value]
    if op == "Fn::Equals":
        return evaluate(value[0], args) == evaluate(value[1], args)
    if op == "Fn::Not":
        return not evaluate(value[0], args)
    if op == "Fn::Contains":
        return evaluate(value[1], args) in value[0]
    if op == "Fn::If":
        cond, yes, no = value
        return evaluate(yes if evaluate(CHILD["Conditions"][cond], args) else no, args)
    if op == "Fn::FindInMap":
        table, profile, key = value
        return CHILD["Mappings"][table][profile][key]
    raise ValueError(op)


class ArchiveContract(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("AUDIT_BASELINE_TEMPLATE"), "supply the pre-change storage template for the regression check")
    def test_existing_storage_definitions_are_identical(self):
        baseline = template(os.environ["AUDIT_BASELINE_TEMPLATE"])
        current = template("pn-infra-storage.yaml")
        for key in ("Enabled", "AccountPolicyEnabled", "RetentionProfile", "ObjectLockMode"):
            del current["Parameters"]["AuditArchive" + key]
        del current["Parameters"]["EnvironmentType"]
        del current["Conditions"]["CreateAuditLogArchive"]
        del current["Resources"]["AuditLogArchive"]
        self.assertEqual(set(current.pop("Rules")), {"AuditArchiveProvisioningInputs", "IngestionRequiresAuditArchive"})
        self.assertEqual(current, baseline)

    def test_rollout_switches(self):
        defaults = PARENT["Parameters"]
        self.assertEqual(defaults["AuditArchiveEnabled"]["Default"], "false")
        self.assertEqual(defaults["AuditArchiveAccountPolicyEnabled"]["Default"], "false")
        self.assertEqual(defaults["AuditArchiveObjectLockMode"]["Default"], "GOVERNANCE")
        root = PARENT["Resources"]["AuditLogArchive"]
        self.assertEqual(root["DeletionPolicy"], "Retain")
        self.assertFalse(evaluate(PARENT["Conditions"][root["Condition"]], {"AuditArchiveEnabled": "false"}))
        policy = RES["AuditSubscriptionFilterPolicy"]
        self.assertFalse(evaluate(CHILD["Conditions"][policy["Condition"]], {"AccountPolicyEnabled": "false"}))
        self.assertIn("RetentionRule", policy["DependsOn"])
        self.assertNotIn("Condition", RES["RetentionStateMachine"])

    def test_standard_fragment_wiring(self):
        properties = PARENT["Resources"]["AuditLogArchive"]["Properties"]
        self.assertEqual(properties["TemplateURL"], {"Fn::Sub": "${TemplateBucketBaseUrl}/fragments/audit-log-archive.yaml"})
        self.assertEqual(properties["Parameters"]["EnvironmentType"], {"Ref": "EnvironmentType"})
        self.assertNotIn("AuditArchiveTemplateURL", PARENT["Parameters"])
        self.assertNotIn("AuditArchiveEnvironment", PARENT["Parameters"])
        rule = PARENT["Rules"]["AuditArchiveProvisioningInputs"]
        cases = (("false", "", True), ("true", "", False), ("true", "test", True), ("true", "prod", True))
        for flag, env, expected in cases:
            with self.subTest(enabled=flag, env=env):
                ctx = dict(AuditArchiveEnabled=flag, EnvironmentType=env,
                           BucketSuffix="001", AuditArchiveRetentionProfile="SHORT_TERM")
                allowed = not evaluate(rule["RuleCondition"], ctx) or all(
                    evaluate(assertion["Assert"], ctx) for assertion in rule["Assertions"]
                )
                self.assertEqual(allowed, expected)

    def test_profiles_and_modes(self):
        rule = CHILD["Rules"]["StandardOnlyInProduction"]
        lock = RES["AuditArchiveBucket"]["Properties"]["ObjectLockConfiguration"]["Rule"]["DefaultRetention"]
        definition, variables = RES["RetentionStateMachine"]["Properties"]["DefinitionString"]["Fn::Sub"]
        state = json.loads(definition)["States"]["ExtendRetention"]["Arguments"]
        self.assertIn("version-id", state["VersionId"])
        self.assertEqual(state["Retention"]["Mode"], "${AuditArchiveObjectLockMode}")
        for env, profile, mode in itertools.product(
            ["dev", "test", "uat", "hotfix", "prod"], ["SHORT_TERM", "STANDARD"], ["GOVERNANCE", "COMPLIANCE"]
        ):
            with self.subTest(env=env, profile=profile, mode=mode):
                ctx = dict(EnvironmentType=env, AuditArchiveRetentionProfile=profile,
                           AuditArchiveObjectLockMode=mode)
                allowed = not evaluate(rule["RuleCondition"], ctx) or evaluate(rule["Assertions"][0]["Assert"], ctx)
                self.assertEqual(allowed, env == "prod" or profile == "SHORT_TERM")
                self.assertEqual(evaluate(lock["Mode"], ctx), mode)
                if profile == "SHORT_TERM":
                    self.assertEqual(int(evaluate(lock["Days"], ctx)), 1)
                    self.assertEqual([int(evaluate(variables[k], ctx)) for k in ("Retention5YDays","Retention10YDays")], [2,3])
                else:
                    self.assertEqual(evaluate(lock["Years"], ctx), 2)
                lifecycle = RES["AuditArchiveBucket"]["Properties"]["LifecycleConfiguration"]["Rules"]
                expiries = [int(evaluate(item["ExpirationInDays"], ctx)) for item in lifecycle if "ExpirationInDays" in item]
                self.assertEqual(expiries, [2,3,4,4] if profile == "SHORT_TERM" else [737,1833,3660,3660])

    def test_schema_source_and_view(self):
        table = RES["AuditTable"]["Properties"]["TableInput"]
        self.assertEqual([p["Name"] for p in table["PartitionKeys"]], ["tier","dt"])
        dest = RES["AuditDeliveryStream"]["Properties"]["ExtendedS3DestinationConfiguration"]
        fmt = dest["DataFormatConversionConfiguration"]
        self.assertEqual(fmt["SchemaConfiguration"]["TableName"], {"Ref":"AuditTable"})
        serde = fmt["InputFormatConfiguration"]["Deserializer"]["OpenXJsonSerDe"]
        names = {c["Name"] for c in table["StorageDescriptor"]["Columns"]}
        self.assertFalse(serde["CaseInsensitive"])
        self.assertLessEqual(set(serde["ColumnToJsonKeyMappings"]), names)
        view = RES["AuditView"]["Properties"]["TableInput"]
        wrapped = view["ViewOriginalText"]["Fn::Sub"][1]["View"]["Fn::Base64"]["Fn::Sub"]
        encoded = json.loads(wrapped)
        self.assertIn('"$path"', encoded["originalSql"])
        self.assertEqual([c["name"] for c in encoded["columns"]], [c["Name"] for c in view["StorageDescriptor"]["Columns"]])
        self.assertLessEqual({"iun","uid","file_parquet"}, {c["name"] for c in encoded["columns"]})

    def test_partition_routing(self):
        dest = RES["AuditDeliveryStream"]["Properties"]["ExtendedS3DestinationConfiguration"]
        params = [p for proc in dest["ProcessingConfiguration"]["Processors"] for p in proc["Parameters"]]
        query = next(p["ParameterValue"]["Fn::Sub"] for p in params if p["ParameterName"] == "MetadataExtractionQuery")
        query = query.replace("${MaximumFutureSkewSeconds}", "300").replace("${ProjectionStartDate}", "2026-01-01")
        for tags, expected in ((["AUDIT5Y","AUDIT10Y"],"AUDIT10Y"),(["AUDIT10Y","AUDIT5Y"],"AUDIT10Y"),
                               (["AUDIT2Y"],"AUDIT2Y"),(["AUDIT5Y"],"AUDIT5Y"),(["INFO"],None)):
            result = subprocess.run(["jq", "-c", query], input=json.dumps({"time":"2026-01-02T00:00:00Z","tags":tags}),
                                    text=True, capture_output=True)
            if expected:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"tier":expected, "dt":"2026-01-02"})
            else:
                self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
