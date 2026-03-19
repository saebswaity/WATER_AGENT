"""Lab system — git branch-based experimentation for self-healing."""

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path

from kernel.config import load_dna, get_capability, DNA_DIR, BASE_DIR

logger = logging.getLogger("water.lab")


class Lab:
    """Manages the Lab environment for cell experimentation."""

    def __init__(self):
        import git
        self.repo = git.Repo(str(BASE_DIR))
        self.dna = load_dna()

    def has_active_lab(self) -> bool:
        """Check if there's an active lab branch."""
        return any(b.name.startswith("lab/") for b in self.repo.branches)

    def get_active_lab_branch(self) -> str | None:
        for b in self.repo.branches:
            if b.name.startswith("lab/"):
                return b.name
        return None

    def create_lab(self, healing_id: str) -> str:
        """Create a new lab branch for experimentation."""
        if self.has_active_lab():
            raise LabError("A lab branch already exists. Only one lab at a time.")

        branch_name = f"lab/{healing_id}"
        self.repo.create_head(branch_name)
        self.repo.heads[branch_name].checkout()
        logger.info(f"Created lab branch: {branch_name}")
        return branch_name

    def write_experiment(self, code: str) -> Path:
        """Write experimental transform code to the lab."""
        cap = get_capability(self.dna, "transform_invoice")
        transform_path = DNA_DIR / cap["script"]

        # Backup current transform
        backup_path = transform_path.with_suffix(".py.backup")
        shutil.copy2(transform_path, backup_path)

        # Write new code
        transform_path.write_text(code)
        logger.info(f"Wrote experimental transform to {transform_path}")
        return transform_path

    def commit_experiment(self, healing_id: str, message: str) -> str:
        """Commit the experimental changes on the lab branch."""
        self.repo.git.add(A=True)
        commit = self.repo.index.commit(f"[lab/{healing_id}] {message}")
        logger.info(f"Committed experiment: {commit.hexsha[:8]}")
        return commit.hexsha

    def get_diff(self) -> str:
        """Get the diff between the lab branch and main."""
        main_branch = self._get_main_branch()
        current = self.repo.active_branch.name
        return self.repo.git.diff(main_branch, current)

    def promote_to_main(self, healing_id: str) -> str:
        """Merge the lab branch into the main branch (approve the experiment)."""
        lab_branch = f"lab/{healing_id}"
        main_branch = self._get_main_branch()

        # Switch to main
        self.repo.heads[main_branch].checkout()

        # Merge with no-ff for a clear history
        self.repo.git.merge(lab_branch, no_ff=True, m=f"Heal: promote lab/{healing_id} to DNA")

        # Delete lab branch
        self.repo.delete_head(lab_branch, force=True)

        # Bump version in DNA
        self._bump_version()

        logger.info(f"Promoted lab/{healing_id} to DNA on {main_branch}")
        return self.repo.head.commit.hexsha

    def discard_lab(self, healing_id: str) -> None:
        """Discard the lab branch (reject the experiment)."""
        lab_branch = f"lab/{healing_id}"
        main_branch = self._get_main_branch()

        # Restore transform from backup
        cap = get_capability(self.dna, "transform_invoice")
        transform_path = DNA_DIR / cap["script"]
        backup_path = transform_path.with_suffix(".py.backup")
        if backup_path.exists():
            shutil.copy2(backup_path, transform_path)
            backup_path.unlink()

        # Switch to main and delete lab branch
        self.repo.heads[main_branch].checkout()
        if lab_branch in [b.name for b in self.repo.branches]:
            self.repo.delete_head(lab_branch, force=True)

        logger.info(f"Discarded lab/{healing_id}")

    def _get_main_branch(self) -> str:
        """Get the name of the main branch."""
        for name in ["main", "master"]:
            if name in [b.name for b in self.repo.branches]:
                return name
        return self.repo.active_branch.name

    def _bump_version(self) -> None:
        """Bump the patch version in cell.yaml."""
        import yaml

        cell_path = DNA_DIR / "cell.yaml"
        with open(cell_path) as f:
            dna = yaml.safe_load(f)

        version = dna["identity"]["version"]
        parts = version.split(".")
        parts[-1] = str(int(parts[-1]) + 1)
        dna["identity"]["version"] = ".".join(parts)

        with open(cell_path, "w") as f:
            yaml.dump(dna, f, default_flow_style=False, sort_keys=False)

        self.repo.git.add(str(cell_path))
        self.repo.index.commit(f"Bump version to {dna['identity']['version']}")


class LabError(Exception):
    pass
