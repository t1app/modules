"""At start: whether this server can keep websites' files (themes.repository)."""

import os
import re
import subprocess
from pathlib import Path

from django.conf import settings
from django.core.checks import Error

GIT_MIN = (2, 43)


def repositories_work(app_configs, **kwargs) -> list[Error]:
    root = Path(settings.SITE_REPOSITORIES)
    try:
        said = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=10)
        found = re.search(r"(\d+)\.(\d+)", said.stdout)
    except (OSError, subprocess.TimeoutExpired):
        found = None
    problems = []
    if found is None or tuple(map(int, found.groups())) < GIT_MIN:
        needed = ".".join(map(str, GIT_MIN))
        problems.append(Error(f"Git {needed} or newer is needed.", id="takeone_themes.E001"))
    try:
        root.mkdir(parents=True, exist_ok=True)
        writable = os.access(root, os.W_OK | os.X_OK)
    except OSError:
        writable = False
    if not writable:
        text = f"SITE_REPOSITORIES ({root}) can't be written: websites' files are kept there."
        problems.append(Error(text, id="takeone_themes.E002"))
    return problems
