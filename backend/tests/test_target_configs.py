"""Run from backend: python -m unittest discover -s tests -v."""
import copy
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from app.main import app


class MemoryStorage:
    def __init__(self):
        self.objects = {}
        self.conflict_next = False

    def write_json(self, key, data):
        if key in self.objects or self.conflict_next:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.objects[key] = copy.deepcopy(data)

    def read_json(self, key):
        if key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return copy.deepcopy(self.objects[key])

    def list_object_keys(self, prefix):
        return [k for k in self.objects if k.startswith(prefix)]


ROOT = "/api/target-configs"
SCHEMA = {"type": "object", "properties": {
    "id": {"type": "string", "minLength": 1},
    "items": {"type": "array", "items": {"type": "integer"}, "minItems": 1},
}, "required": ["id"]}


class TargetConfigTests(unittest.TestCase):
    def setUp(self):
        self.storage = MemoryStorage()
        self.mock = patch("app.services.target_config_service.S3Service", return_value=self.storage)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.payload = {"name": "  Target  ", "schema": copy.deepcopy(SCHEMA)}

    def create(self):
        response = self.client.post(ROOT, json=self.payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_lifecycle(self):
        self.assertEqual(self.client.get(ROOT).json(), {"count": 0, "configs": []})
        v1 = self.create()
        UUID(v1["target_id"])
        self.assertEqual(v1["name"], "Target")
        self.assertEqual(v1["version"], 1)
        path = f'{ROOT}/{v1["target_id"]}'
        self.assertEqual(self.client.get(path).json(), v1)
        self.assertEqual(self.client.get(ROOT).json()["count"], 1)
        self.assertNotIn("schema", self.client.get(ROOT).json()["configs"][0])
        unchanged = self.client.post(path + "/versions", json={**self.payload, "base_version": 1})
        self.assertEqual(unchanged.status_code, 200)
        self.assertEqual(unchanged.json(), v1)
        self.payload["schema"]["properties"]["id"]["minLength"] = 2
        changed = self.client.post(path + "/versions", json={**self.payload, "base_version": 1, "change_note": "Stricter identifier"})
        self.assertEqual(changed.status_code, 201, changed.text)
        v2 = changed.json()
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["parent_version"], 1)
        self.assertEqual(v2["created_at"], v1["created_at"])
        self.assertEqual(v2["target_id"], v1["target_id"])
        self.assertEqual(self.client.get(path + "?version=1").json(), v1)
        self.assertEqual(self.client.get(path).json(), v2)
        self.assertEqual([v["version"] for v in self.client.get(path + "/versions").json()["versions"]], [2, 1])
        self.assertEqual(self.client.post(path + "/versions", json={**self.payload, "base_version": 1}).status_code, 409)
        self.assertTrue(all(k.startswith("metadata/target_configs/") for k in self.storage.objects))

    def test_invalid_schema(self):
        for schema in [{"type": "array"}, {"type": "object", "properties": {"x": {"type": "nope"}}},
                       {"type": "object", "properties": {"x": {"minLength": -1}}},
                       {"type": "object", "$schema": "http://json-schema.org/draft-07/schema#"}]:
            with self.subTest(schema=schema):
                self.assertEqual(self.client.post(ROOT, json={"name": "bad", "schema": schema}).status_code, 422)
        self.assertEqual(self.client.post(ROOT, json={**self.payload, "target_id": str(uuid4())}).status_code, 422)
        self.assertEqual(len(self.storage.objects), 0)

    def test_import_and_templates(self):
        response = self.client.post(ROOT + "/validate", json={"schema": SCHEMA})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["schema"], SCHEMA)
        templates = self.client.get(ROOT + "/templates").json()
        self.assertGreaterEqual(len(templates), 3)
        for template in templates:
            response = self.client.get(ROOT + "/templates/" + template["template_id"])
            self.assertEqual(response.json(), template)
            self.assertEqual(self.client.post(ROOT + "/validate", json={"schema": template["schema"]}).status_code, 200)
        self.assertEqual(self.client.get(ROOT + "/templates/unknown").status_code, 404)
        self.assertEqual(len(self.storage.objects), 0)

    def test_missing_and_conflict(self):
        path = ROOT + "/" + str(uuid4())
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(path + "?version=1").status_code, 404)
        self.assertEqual(self.client.get(path + "/versions").status_code, 404)
        self.assertEqual(self.client.get(ROOT + "/invalid").status_code, 422)
        v1 = self.create()
        self.storage.conflict_next = True
        self.payload["description"] = "Changed"
        response = self.client.post(f'{ROOT}/{v1["target_id"]}/versions', json={**self.payload, "base_version": 1})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.storage.objects), 1)


if __name__ == "__main__":
    unittest.main()
