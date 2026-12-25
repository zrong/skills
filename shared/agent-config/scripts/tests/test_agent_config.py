import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import agent_config  # noqa: E402


class AgentConfigTests(unittest.TestCase):
    def test_hermes_sibling_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            skill = root / "hermes/skills/demo"
            cwd = root / "work"
            for base in (root / ".agents", skill.parent.parent, cwd):
                scripts = base / "skills/tool/scripts"
                scripts.mkdir(parents=True)
                (scripts / "pyproject.toml").touch()
                found = agent_config.find_skill_scripts(
                    "tool", cwd=cwd, skill_dir=skill, home=root, env={})
                self.assertEqual(found, scripts)


    def test_lookup_priority_and_global_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cwd = root / "repo" / "work"
            skill_dir = root / "skill"
            git_config = root / "repo" / agent_config.CONFIG_FILENAME
            global_config = root / "home" / ".agents" / agent_config.CONFIG_FILENAME
            cwd.mkdir(parents=True)
            skill_dir.mkdir()
            (root / "repo" / ".git").mkdir()
            global_config.parent.mkdir(parents=True)

            locations = [
                global_config,
                git_config,
                skill_dir / agent_config.CONFIG_FILENAME,
                cwd / agent_config.CONFIG_FILENAME,
            ]
            for expected in locations:
                expected.write_text(f"source = '{expected.name}'\n", encoding="utf-8")
                found = agent_config.find_config(
                    skill_dir,
                    cwd=cwd,
                    global_config=global_config,
                )
                self.assertEqual(found, expected.resolve())

    def test_candidates_are_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            candidates = agent_config.config_candidates(
                root,
                cwd=root,
                global_config=root / agent_config.CONFIG_FILENAME,
            )
            self.assertEqual(
                candidates,
                ((root / agent_config.CONFIG_FILENAME).resolve(),),
            )

    def test_explicit_relative_path_uses_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "custom.toml"
            config_path.write_text("enabled = true\n", encoding="utf-8")
            config, source = agent_config.load_config(
                root / "skill",
                path="custom.toml",
                cwd=root,
            )
            self.assertTrue(config["enabled"])
            self.assertEqual(source, config_path.resolve())

    def test_missing_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()  # 隔离外层工作区的真实配置
            kwargs = {
                "cwd": root / "work",
                "global_config": root / "global.toml",
            }
            config, source = agent_config.load_config(root / "skill", **kwargs)
            self.assertEqual((config, source), ({}, None))

            with self.assertRaises(agent_config.ConfigNotFoundError):
                agent_config.load_config(root / "skill", missing="raise", **kwargs)
            with self.assertRaises(agent_config.ConfigNotFoundError):
                agent_config.load_config(
                    root / "skill",
                    path="missing.toml",
                    **kwargs,
                )
            with self.assertRaisesRegex(ValueError, "missing"):
                agent_config.load_config(
                    root / "skill",
                    missing="invalid",
                    **kwargs,
                )

    def test_load_section_validates_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / agent_config.CONFIG_FILENAME
            config_path.write_text("[demo]\nenabled = true\n", encoding="utf-8")
            section, source = agent_config.load_section("demo", root, cwd=root)
            self.assertEqual(section, {"enabled": True})
            self.assertEqual(source, config_path.resolve())

            config_path.write_text("demo = 'invalid'\n", encoding="utf-8")
            with self.assertRaisesRegex(TypeError, r"\[demo\]"):
                agent_config.load_section("demo", root, cwd=root)

    def test_skill_lookup_priority_and_symlink_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            cwd = repo / "sub"
            home = root / "home"
            cwd.mkdir(parents=True)
            (repo / ".git").mkdir()

            def make_skill(base: Path) -> Path:
                scripts = base / "scripts"
                scripts.mkdir(parents=True, exist_ok=True)
                (base / "SKILL.md").write_text("---\nname: object-storage\n---\n", encoding="utf-8")
                (scripts / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
                return scripts.resolve()

            global_scripts = make_skill(home / ".agents" / "skills" / "object-storage")
            found = agent_config.find_skill_scripts(
                "object-storage",
                cwd=cwd,
                home=home,
                env={},
            )
            self.assertEqual(found, global_scripts)

            # Repo-level .agents symlink overrides global
            real_repo_skill = root / "real_skill"
            repo_scripts = make_skill(real_repo_skill)
            (repo / ".agents" / "skills").mkdir(parents=True)
            (repo / ".agents" / "skills" / "object-storage").symlink_to(real_repo_skill)
            found = agent_config.find_skill_scripts(
                "object-storage",
                cwd=cwd,
                home=home,
                env={},
            )
            self.assertEqual(found, repo_scripts)

            # Explicit environment variable overrides everything
            env_scripts = make_skill(root / "env_skill")
            found = agent_config.find_skill_scripts(
                "object-storage",
                cwd=cwd,
                home=home,
                env={"OBJECT_STORAGE_SKILL_DIR": str(env_scripts.parent)},
            )
            self.assertEqual(found, env_scripts)

    def test_find_skill_raises_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(agent_config.SkillNotFoundError):
                agent_config.find_skill_scripts(
                    "missing-skill",
                    cwd=root,
                    home=root / "home",
                    env={},
                )


if __name__ == "__main__":
    unittest.main()
