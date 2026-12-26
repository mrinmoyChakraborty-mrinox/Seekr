import asyncio, faulthandler, unittest,sys
faulthandler.dump_traceback_later(25,exit=True)
class TestLoop(asyncio.ProactorEventLoop):
    def _make_self_pipe(self):
        self._ssock = self._csock = None
        self.tick()
    def tick(self):
        self.call_later(.01,self.tick)
    def _write_to_self(self): pass
    def _close_self_pipe(self): pass
    def _loop_self_reading(self,*args): pass
asyncio.events.new_event_loop=TestLoop
if "probe" not in sys.argv:
    unittest.main(module=None,argv=["test","discover","-s","tests","-v"])
import uvicorn,httpx,time,importlib.util
from app.discovery import usage
print("SDK available",bool(importlib.util.find_spec("tavily")))
async def main():
    server=uvicorn.Server(uvicorn.Config("app.main:app",host="127.0.0.1",port=8787))
    task=asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done(): return await task
            await asyncio.sleep(.05)
        async with httpx.AsyncClient(timeout=1,trust_env=False) as c:
            for q in ["Python list sorting documentation","Cloudflare Workers pricing","NASA Mars rover missions","Boeing 2018 annual report","Kolkata metro route map"]:
                t=time.perf_counter()
                try:
                    r=await c.post("http://127.0.0.1:8787/find",json=dict(contract="agent-search/1",query=q,role=None,freshness=None))
                    print(q,r.status_code,r.json().get("error",{}).get("code"),round(1000*(time.perf_counter()-t)),usage)
                except Exception as e: print(q,type(e).__name__)
    finally:
        server.should_exit=True
        await task
import threading; worker=threading.Thread(target=lambda: asyncio.run(main())); worker.start(); worker.join()
