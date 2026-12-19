import asyncio
import os
import tempfile
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import maa_remote

async def main():
    from gateway import plugin_messages
    from gateway import session_context
    from hermes_cli import plugin_messages as facade
    bot=Obj(platform="qqbot",user_id="verified-2",chat_id="verified-2",chat_type="dm")
    identity=maa_remote._from_source(bot)
    config={"operators":[{"platform":"qqbot","user_id":"verified-2","chat_id":"verified-2"}]}
    ctx=Obj(_manager=Obj(home_path=Path.cwd()),plugin_id="maa_remote")
    wrong=plugin_messages.PostTarget(platform="qqbot",chat_id="verified-1",adapter=object())
    right=plugin_messages.PostTarget(platform="qqbot",chat_id="verified-2",adapter=object())
    with (patch.object(facade,"_gateway_loop",return_value=(object(),asyncio.get_running_loop())),
          patch.object(session_context,"bound_session_key",return_value="test-key"),
          plugin_messages.bind_live_source(bot),
          patch.object(maa_remote,"_settings",return_value=config),
          patch.object(plugin_messages,"resolve",side_effect=[(wrong,None),(right,None),(right,None)]),
          patch.object(plugin_messages,"post",new=AsyncMock(return_value={"ok":True})) as send):
        assert await maa_remote._post_summary(ctx,identity,"must not go to the other chat") is None
        send.assert_not_awaited()
        assert await maa_remote._post_summary(ctx,identity,"receipt") is right
        send.assert_awaited_once_with(right,"receipt",plugin_id="maa_remote")
        config["operators"][0]["user_id"]="revoked"
        assert await maa_remote._post_summary(ctx,identity,"must not go to revoked account") is None
        assert send.await_count==1
    print("PASS: wrong QQ route and revoked operator did not receive receipts")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="maa-qq-scope-") as tmp:
        os.environ["HERMES_HOME"]=tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"]="1"
        asyncio.run(main())
