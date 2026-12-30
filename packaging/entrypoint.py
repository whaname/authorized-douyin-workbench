from __future__ import annotations

import os
import traceback
from pathlib import Path

from reuse_workbench.launcher import main


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException:
        base = Path(
            os.environ.get(
                "CONTENT_WORKBENCH_HOME",
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AuthorizedDouyinWorkbench",
            )
        )
        try:
            base.mkdir(parents=True, exist_ok=True)
            (base / "startup-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        raise

