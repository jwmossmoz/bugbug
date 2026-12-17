"""Best-effort sccache measurements for one build_firefox invocation."""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

log = logging.getLogger(__name__)


def _counters(data: bytes) -> dict[str, int]:
    stats = json.loads(data)["stats"]
    # Newer sccache versions break down hits, misses and errors by language.
    counters = {}
    for key in (
        "compile_requests",
        "requests_not_cacheable",
        "cache_hits",
        "cache_misses",
        "cache_errors",
        "cache_read_errors",
        "cache_write_errors",
    ):
        value = stats[key]
        counters[key] = (
            sum(value["counts"].values()) if isinstance(value, dict) else value
        )
    return counters


async def _snapshot(env: dict[str, str]) -> dict[str, int] | None:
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
            return _counters(data)
    except Exception:
        log.exception("Could not read sccache counters")
    return None


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@asynccontextmanager
async def record_build(path: Path | None, env: dict[str, str], target: str | None):
    record = {"target": target, "returncode": None}
    cache = env.get("CCACHE")
    enabled = (
        Path(cache).name == "sccache"
        if cache
        else env.get("SCCACHE_DIR") or env.get("USE_SCCACHE")
    )
    if not path or not enabled or env.get("SCCACHE_DISABLE") == "1":
        yield record
        return

    # The Android and webcompat mozconfigs use prebuilt binaries.
    try:
        artifact = b"--enable-artifact-builds" in Path(env["MOZCONFIG"]).read_bytes()
    except OSError:
        artifact = False
    if artifact:
        yield record
        return

    before = await _snapshot(env)
    # CI can stop its daemon before mach returns. Firefox writes a report before
    # shutdown on full builds, but not for directory targets or early failures.
    if not target:
        env["SCCACHE_VERBOSE_STATS"] = "1"
        upload = env.setdefault("UPLOAD_PATH", str(path.parent))
        report = Path(upload) / "sccache-stats.json"
        previous = _mtime(report)
    started = time.monotonic()
    try:
        yield record
    finally:
        try:
            record["duration_s"] = round(time.monotonic() - started, 3)
            after = None
            if not target and report.is_file() and _mtime(report) != previous:
                try:
                    after = _counters(report.read_bytes())
                except OSError, ValueError, KeyError, TypeError, AttributeError:
                    log.warning("Invalid Firefox sccache report", exc_info=True)
            if after:
                record["source"] = "firefox"
            else:
                after = await _snapshot(env)
                record["source"] = "daemon" if after else "unavailable"
            if after is not None:
                if before and all(value >= before[k] for k, value in after.items()):
                    record["delta"] = {
                        k: value - before[k] for k, value in after.items()
                    }
                else:
                    record["snapshot"] = after
            with path.open("a") as stream:
                stream.write(json.dumps(record) + "\n")
        except Exception:
            log.exception("Could not record sccache statistics")
