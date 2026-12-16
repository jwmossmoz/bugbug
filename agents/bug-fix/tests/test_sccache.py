from unittest.mock import AsyncMock, Mock

import pytest
from agent_tools.firefox import FirefoxContext
from hackbot_agents.bug_fix import __main__ as entrypoint
from hackbot_agents.bug_fix.agent import _write_mozconfig


@pytest.mark.parametrize("report", [None, "", '{"stats": {"compile_requests": 42}}'])
async def test_publish_latest_sccache_stats(tmp_path, monkeypatch, report):
    monkeypatch.setenv("BUG_ID", "123")
    monkeypatch.setenv("BROKER_URL", "http://broker")
    fx = FirefoxContext.from_source_repo(tmp_path)
    fx.objdir.mkdir()
    stats = fx.objdir / "sccache-stats.json"
    stats.write_text('{"stats": {"compile_requests": 99}}')
    ctx = Mock(firefox=fx, prepare_repo=AsyncMock())

    async def run(**kwargs):
        _write_mozconfig(fx)
        config = fx.mozconfig.read_text()
        assert "export SCCACHE_VERBOSE_STATS=1" in config
        assert f"export UPLOAD_PATH={fx.objdir}" in config
        if report is not None:
            stats.write_text(report)
        return "done"

    monkeypatch.setattr(entrypoint, "run_bug_fix", run)
    assert await entrypoint.main(ctx) == "done"
    if report:
        ctx.publish_json.assert_called_once_with(
            "logs/sccache-stats.json", {"stats": {"compile_requests": 42}}
        )
    else:
        ctx.publish_json.assert_not_called()
