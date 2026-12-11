import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEO_S = ROOT / "video_s"

FORBIDDEN_IMPORTS = {"requests", "sqlite3", "platform"}
FORBIDDEN_CALLS = {"os.system", "sys.platform"}


def iter_py_files():
    for p in VIDEO_S.rglob("*.py"):
        yield p


class TestForbidden(unittest.TestCase):
    def test_no_forbidden_imports(self):
        for p in iter_py_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertNotIn(a.name.split(".")[0], FORBIDDEN_IMPORTS, f"{p}: forbidden import {a.name}")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], FORBIDDEN_IMPORTS, f"{p}: forbidden import {node.module}")

    def test_no_os_system_or_sys_platform(self):
        for p in iter_py_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    if node.value.id == "os" and node.attr == "system":
                        self.fail(f"{p}: os.system forbidden")
                    if node.value.id == "sys" and node.attr == "platform":
                        self.fail(f"{p}: sys.platform forbidden")

    def test_subprocess_only_under_tools(self):
        for p in iter_py_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.split(".")[0] == "subprocess":
                            self.assertIn("tools", p.relative_to(VIDEO_S).parts, f"{p}: subprocess outside video_s/tools/")
                elif isinstance(node, ast.ImportFrom):
                    if (node.module or "").split(".")[0] == "subprocess":
                        self.assertIn("tools", p.relative_to(VIDEO_S).parts, f"{p}: subprocess outside video_s/tools/")

    def test_urllib_only_under_llm(self):
        for p in iter_py_files():
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.split(".")[0] == "urllib":
                            self.assertEqual(p.relative_to(VIDEO_S).name, "llm.py", f"{p}: urllib outside video_s/llm.py")
                elif isinstance(node, ast.ImportFrom):
                    if (node.module or "").split(".")[0] == "urllib":
                        self.assertEqual(p.relative_to(VIDEO_S).name, "llm.py", f"{p}: urllib outside video_s/llm.py")

    def test_no_mcp(self):
        for p in iter_py_files():
            self.assertNotIn("mcp", p.read_text(encoding="utf-8").lower(), f"{p}: mcp forbidden")

    def test_prompt_size(self):
        prompt = ROOT / "prompts" / "system.md"
        self.assertTrue(prompt.exists(), "prompts/system.md missing")
        size = prompt.stat().st_size
        self.assertLessEqual(size, 4096, f"system prompt too large: {size} bytes")

    def test_vision_prompt_size(self):
        prompt = ROOT / "prompts" / "vision_check.md"
        self.assertTrue(prompt.exists(), "prompts/vision_check.md missing")
        size = prompt.stat().st_size
        self.assertLessEqual(size, 1500, f"vision prompt too large: {size} bytes")

    def test_skills_size(self):
        skills = sorted((ROOT / "skills").glob("*.md"))
        self.assertTrue(skills, "no skills found")
        for p in skills:
            lines = p.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(lines), 150, f"{p.name} too long: {len(lines)} lines")


if __name__ == "__main__":
    unittest.main()
