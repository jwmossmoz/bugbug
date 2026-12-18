"""Check the desktop mozconfig as mach would source it."""

import subprocess

from agent_tools.firefox import FirefoxContext
from hackbot_agents.bug_fix.agent import _write_mozconfig


def test_sccache_basedirs(tmp_path):
    ctx = FirefoxContext.from_source_repo(tmp_path, objdir="custom obj")
    _write_mozconfig(ctx)

    def basedirs(**env):
        return subprocess.check_output(
            [
                "/bin/sh",
                "-ec",
                "ac_add_options() { :; }; mk_add_options() { :; }; "
                'topsrcdir=$1; . "$2"; printf %s "$SCCACHE_BASEDIRS"',
                "sh",
                ctx.source_dir,
                ctx.mozconfig,
            ],
            env={"CCACHE": "sccache", "SCCACHE_GCS_RW_MODE": "READ_ONLY", **env},
            text=True,
        )

    state = tmp_path / "build state"
    remote = {"SCCACHE_GCS_BUCKET": "test", "MOZBUILD_STATE_PATH": str(state)}
    prefix = f"{ctx.objdir}:{ctx.source_dir}:"
    assert basedirs(**remote) == f"{prefix}{state}/sysroot-x86_64-linux-gnu"
    assert basedirs(**remote, SYSROOT="/custom") == f"{prefix}/custom"
    assert basedirs(**remote, SCCACHE_BASEDIRS="/explicit") == "/explicit"
    assert basedirs(**remote, SCCACHE_GCS_RW_MODE="READ_WRITE") == ""
    assert basedirs() == ""
