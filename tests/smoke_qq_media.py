"""Exercise the installed QQ adapter without actual outbound network calls."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(os.environ["LOCALAPPDATA"])/"hermes"/"plugins"))

def main():
    with tempfile.TemporaryDirectory(prefix="maa-qq-media-") as tmp:
        os.environ["HERMES_HOME"]=tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"]="1"
        from gateway.config import PlatformConfig
        from gateway.platform_registry import PlatformEntry, platform_registry
        from gateway.plugin_messages import PostTarget, post
        from qqbot.adapter import QQAdapter
        platform_registry.register(PlatformEntry("qqbot","Mock QQ",lambda _:None,lambda:True))
        adapter=QQAdapter(PlatformConfig(extra={"app_id":"fake","client_secret":"fake","markdown_support":False}))
        sent=[]
        async def connected():
            return True
        async def upload(chat_type,chat_id,path,file_type,filename):
            assert (chat_type,chat_id)==("c2c","local-test")
            assert Path(path).read_bytes()==b"fixture"
            return {"file_info":"fake-file-info"}
        async def api(method,path,body):
            assert (method,path)==("POST","/v2/users/local-test/messages")
            sent.append(body)
            return {"id":str(len(sent))}
        adapter._ensure_connected=connected
        adapter._upload_local_file=upload
        adapter._api_request=api
        path=Path(tmp)/"fixture.png"
        path.write_bytes(b"fixture")
        async def exercise():
            target=PostTarget(platform="qqbot",chat_id="local-test",adapter=adapter)
            assert (await post(target,"Task complete",plugin_id="maa_remote"))["ok"]
            assert (await target.adapter.send_image_file(target.chat_id,str(path))).success
            assert sent[0]["content"]=="Task complete"
            assert sent[1]["media"]["file_info"]=="fake-file-info"
            assert "msg_id" not in sent[1]
        asyncio.run(exercise())
        print("PASS: Hermes summary followed by native QQ image on the same resolved DM (mock API)")
if __name__=="__main__":
    main()
