import importlib.util
import pathlib
import sys
import types
import unittest


def _install_genlayer_stub():
    """Install a lightweight genlayer SDK stub for offline contract unit tests."""
    mod = types.ModuleType("genlayer")

    class Address:
        def __init__(self, hex_addr: str):
            self.as_hex = hex_addr.lower()

        def __eq__(self, other):
            return isinstance(other, Address) and self.as_hex == other.as_hex

        def __hash__(self):
            return hash(self.as_hex)

        def __str__(self):
            return self.as_hex

    class u256(int):
        def __new__(cls, value=0):
            iv = int(value)
            if iv < 0:
                raise ValueError("u256 cannot be negative")
            return super().__new__(cls, iv)

    class DynArray(list):
        def __new__(cls, *args, **kwargs):
            raise TypeError("this class can't be instantiated by user")

        @classmethod
        def _allocate(cls):
            return list.__new__(cls)

        def __class_getitem__(cls, item):
            return cls

    class TreeMap(dict):
        def __new__(cls, *args, **kwargs):
            raise TypeError("this class can't be instantiated by user")

        @classmethod
        def _allocate(cls):
            return dict.__new__(cls)

        def __class_getitem__(cls, item):
            return cls

    class _BaseContract:
        def __new__(cls, *args, **kwargs):
            inst = super().__new__(cls)
            for name, ann in getattr(cls, "__annotations__", {}).items():
                ann_str = str(ann)
                if "DynArray" in ann_str:
                    setattr(inst, name, DynArray._allocate())
                elif "TreeMap" in ann_str:
                    setattr(inst, name, TreeMap._allocate())
            return inst

    def allow_storage(cls):
        return cls

    class _Message:
        sender_address = Address("0x1111111111111111111111111111111111111111")

    class _WebResponse:
        def __init__(self, status: int, body: bytes):
            self.status = status
            self.body = body

    class _Web:
        def __init__(self):
            self.get_handler = lambda url: _WebResponse(200, b"Documentation and contract source code")
            self.render_handler = lambda url, mode="text": "Complete GenLayer documentation and tests"

        def get(self, url: str):
            return self.get_handler(url)

        def render(self, url: str, mode: str = "text"):
            return self.render_handler(url, mode=mode)

    class _Nondet:
        def __init__(self):
            self.web = _Web()
            self.exec_prompt_handler = (
                lambda prompt: '{"compliant": true, "category": "contract", "quality_score": 88, "reason": "Well-documented contract"}'
            )

        def exec_prompt(self, prompt: str):
            return self.exec_prompt_handler(prompt)

    class _EqPrinciple:
        def __init__(self):
            self.last_comparative_principle = ""
            self.last_comparative_output = ""

        def strict_eq(self, fn):
            return fn()

        def prompt_comparative(self, fn, principle: str):
            self.last_comparative_principle = principle
            self.last_comparative_output = fn()
            return self.last_comparative_output

    class _Public:
        @staticmethod
        def write(fn):
            return fn

        @staticmethod
        def view(fn):
            return fn

    class _GL:
        Contract = _BaseContract
        message = _Message()
        nondet = _Nondet()
        eq_principle = _EqPrinciple()
        public = _Public()

    mod.Address = Address
    mod.u256 = u256
    mod.DynArray = DynArray
    mod.TreeMap = TreeMap
    mod.allow_storage = allow_storage
    mod.gl = _GL()
    sys.modules["genlayer"] = mod
    return mod


def _load_contract_module():
    stub = _install_genlayer_stub()
    contract_path = pathlib.Path(__file__).resolve().parents[1] / "contracts" / "semantic_registry.py"
    spec = importlib.util.spec_from_file_location("semantic_registry", contract_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, stub


class TestSemanticRegistry(unittest.TestCase):
    def setUp(self):
        self.mod, self.gl_mod = _load_contract_module()
        self.owner = self.gl_mod.Address("0x1111111111111111111111111111111111111111")
        self.alice = self.gl_mod.Address("0x2222222222222222222222222222222222222222")
        self.bob = self.gl_mod.Address("0x3333333333333333333333333333333333333333")
        self.gl_mod.gl.message.sender_address = self.owner
        self.reg = self.mod.SemanticRegistry(min_quality_score=70, max_entries_per_author=2)

    def test_submit_and_verify_entry(self):
        self.gl_mod.gl.message.sender_address = self.alice
        status = self.reg.submit_entry(
            "sla-oracle",
            "GenLayer SLA Oracle",
            "https://github.com/example/sla-oracle",
            "contract",
        )
        self.assertEqual(status, "VERIFIED")
        self.assertTrue(self.reg.is_verified("sla-oracle"))
        self.assertEqual(self.reg.list_entries("VERIFIED"), ["sla-oracle"])
        entry = self.reg.get_entry("sla-oracle")
        self.assertEqual(entry["quality_score"], 88)
        self.assertEqual(entry["assigned_category"], "contract")

    def test_rejected_then_resubmitted_and_challenged(self):
        self.gl_mod.gl.message.sender_address = self.alice
        # Low quality score (< 70) -> REJECTED
        self.gl_mod.gl.nondet.exec_prompt_handler = (
            lambda prompt: '{"compliant": true, "category": "tool", "quality_score": 45, "reason": "Missing tests and docs"}'
        )
        status = self.reg.submit_entry(
            "draft-tool",
            "Draft Tool",
            "https://example.com/draft",
            "tool",
        )
        self.assertEqual(status, "REJECTED")
        self.assertFalse(self.reg.is_verified("draft-tool"))

        # Other user cannot overwrite Alice's rejected slug
        self.gl_mod.gl.message.sender_address = self.bob
        with self.assertRaises(ValueError):
            self.reg.submit_entry("draft-tool", "Hijack", "https://example.com/other", "tool")

        # Alice improves the resource and resubmits with a new URL
        self.gl_mod.gl.message.sender_address = self.alice
        self.gl_mod.gl.nondet.exec_prompt_handler = (
            lambda prompt: '```json\n{"compliant": true, "category": "tool", "quality_score": 91, "reason": "Full docs and tests added"}\n```'
        )
        status = self.reg.submit_entry(
            "draft-tool",
            "Improved Tool",
            "https://example.com/v2",
            "tool",
        )
        self.assertEqual(status, "VERIFIED")

        # Challenge succeeds when source URL later returns 404 -> REVOKED
        self.gl_mod.gl.message.sender_address = self.bob
        self.gl_mod.gl.nondet.web.get_handler = lambda url: types.SimpleNamespace(status=404, body=b"Not Found")
        new_status = self.reg.challenge_entry("draft-tool")
        self.assertEqual(new_status, "REVOKED")
        self.assertFalse(self.reg.is_verified("draft-tool"))
        self.assertEqual(self.reg.get_entry("draft-tool")["challenge_count"], 1)

    def test_anti_spam_quotas_dedup_and_permissions(self):
        self.gl_mod.gl.message.sender_address = self.alice
        self.reg.submit_entry("item-1", "Item One", "https://example.com/1", "contract")
        self.reg.submit_entry("item-2", "Item Two", "https://example.com/2", "research")

        # Duplicate URL rejected
        with self.assertRaises(ValueError):
            self.reg.submit_entry("item-3", "Item Three", "https://example.com/1", "contract")

        # Author quota (max 2) enforced
        with self.assertRaises(ValueError):
            self.reg.submit_entry("item-3", "Item Three", "https://example.com/3", "contract")

        # Non-owner cannot change policy or directly revoke
        with self.assertRaises(PermissionError):
            self.reg.update_policy("New rubric", "contract", 50, 10)
        with self.assertRaises(PermissionError):
            self.reg.revoke_entry("item-1", "Spam")

        # Owner can revoke
        self.gl_mod.gl.message.sender_address = self.owner
        self.reg.revoke_entry("item-1", "Deprecated artifact")
        self.assertEqual(self.reg.get_entry("item-1")["status"], "REVOKED")

    def test_comparative_principle_enforces_cutoff_agreement_at_boundary(self):
        import json

        self.gl_mod.gl.message.sender_address = self.owner
        default_reg = self.mod.SemanticRegistry()  # default cutoff = 60

        # Score 59 -> passes_cutoff must be False and principle must require agreement on passes_cutoff
        self.gl_mod.gl.message.sender_address = self.alice
        self.gl_mod.gl.nondet.exec_prompt_handler = (
            lambda prompt: '{"compliant": true, "category": "tool", "quality_score": 59, "reason": "Borderline below cutoff"}'
        )
        status_59 = default_reg.submit_entry("tool-59", "Tool 59", "https://example.com/t59", "tool")
        self.assertEqual(status_59, "REJECTED")
        out_59 = json.loads(self.gl_mod.gl.eq_principle.last_comparative_output)
        self.assertFalse(out_59["passes_cutoff"])
        principle = self.gl_mod.gl.eq_principle.last_comparative_principle
        self.assertIn("passes_cutoff", principle)
        self.assertIn("60", principle)
        self.assertIn("opposite sides", principle)

        # Score 60 -> passes_cutoff must be True and status VERIFIED
        self.gl_mod.gl.nondet.exec_prompt_handler = (
            lambda prompt: '{"compliant": true, "category": "tool", "quality_score": 60, "reason": "Meets cutoff"}'
        )
        status_60 = default_reg.submit_entry("tool-60", "Tool 60", "https://example.com/t60", "tool")
        self.assertEqual(status_60, "VERIFIED")
        out_60 = json.loads(self.gl_mod.gl.eq_principle.last_comparative_output)
        self.assertTrue(out_60["passes_cutoff"])

        # Challenge also uses the same cutoff-enforced comparative principle (score 59 -> REVOKED)
        self.gl_mod.gl.message.sender_address = self.bob
        self.gl_mod.gl.nondet.exec_prompt_handler = (
            lambda prompt: '{"compliant": true, "category": "tool", "quality_score": 59, "reason": "Dropped below cutoff"}'
        )
        challenged = default_reg.challenge_entry("tool-60")
        self.assertEqual(challenged, "REVOKED")
        out_chal = json.loads(self.gl_mod.gl.eq_principle.last_comparative_output)
        self.assertFalse(out_chal["passes_cutoff"])


if __name__ == "__main__":
    unittest.main()
