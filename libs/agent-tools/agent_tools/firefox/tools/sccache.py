"""Best-effort sccache snapshots for one build_firefox invocation."""

import asyncio
import json
import logging
import os
import shutil
import stat
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

log = logging.getLogger(__name__)


def _skip_reason(env: dict[str, str]) -> str | None:
    cache = env.get("CCACHE")
    if env.get("SCCACHE_DISABLE") == "1" or (cache and Path(cache).name != "sccache"):
        return "disabled"
    if not (cache or env.get("SCCACHE_DIR") or env.get("USE_SCCACHE")):
        return "not_configured_in_env"
    # The Android and webcompat mozconfigs request prebuilt binaries.
    try:
        lines = Path(env["MOZCONFIG"]).read_text().splitlines()
        if any(
            line.strip() == "ac_add_options --enable-artifact-builds" for line in lines
        ):
            return "artifact"
    except OSError, UnicodeError:
        pass
    return None


async def _snapshot(env: dict[str, str]) -> dict | None:
    try:
        # Firefox can bootstrap sccache outside PATH or fetch it from a CI task.
        state = Path(env.get("MOZBUILD_STATE_PATH", Path.home() / ".mozbuild"))
        paths = [state / "sccache", Path.home() / ".mozbuild/sccache", env["PATH"]]
        if env.get("MOZ_FETCHES_DIR"):
            paths.insert(0, Path(env["MOZ_FETCHES_DIR"]) / "sccache")
        binary = shutil.which(
            env.get("CCACHE") or "sccache", path=os.pathsep.join(map(str, paths))
        )
        if binary:
            data = await asyncio.to_thread(
                subprocess.check_output,
                [binary, "--show-stats", "--stats-format=json"],
                env=env,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return _parse(data)
    except Exception:
        log.exception("Could not read sccache counters")
    return None


def _parse(data: bytes) -> dict | None:
    report = json.loads(data)
    if isinstance(report, dict) and isinstance(report.get("stats"), dict):
        return report
    return None


def _mtime(path: Path) -> int | None:
    try:
        info = path.lstat()
        return info.st_mtime_ns if stat.S_ISREG(info.st_mode) else None
    except OSError:
        return None


def _fresh_report(path: Path, previous: int | None) -> dict | None:
    # Do not reuse a previous build's report when mach exits early.
    current = _mtime(path)
    if current is None or current == previous:
        return None
    try:
        return _parse(path.read_bytes())
    except OSError, ValueError:
        log.warning("Invalid Firefox sccache report", exc_info=True)
        return None


@asynccontextmanager
async def record_build(path: Path | None, env: dict[str, str], target: str | None):
    record = {"target": target, "returncode": None}
    if not path:
        yield record
        return

    # Never set UPLOAD_PATH: mach can use it to manage the daemon itself.
    upload = env.get("UPLOAD_PATH")
    report = Path(upload) / "sccache-stats.json" if upload and not target else None
    previous = _mtime(report) if report else None
    skipped = _skip_reason(env)
    if not skipped:
        record["before"] = await _snapshot(env)
    started = time.monotonic()
    try:
        yield record
    finally:
        try:
            record["duration_s"] = round(time.monotonic() - started, 3)
            after = _fresh_report(report, previous) if report else None
            if after:
                record.update(source="firefox", after=after)
            elif skipped:
                record["skipped"] = skipped
            else:
                after = await _snapshot(env)
                record.update(source="daemon" if after else "unavailable", after=after)
                # An inactive daemon can return a report with all counters zero.
                if after and not after["stats"].get("compile_requests"):
                    record["indeterminate"] = True
            with path.open("a") as stream:
                stream.write(json.dumps(record) + "\n")
        except Exception:
            log.exception("Could not record sccache statistics")
