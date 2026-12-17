import asyncio, json, os, sys, edge_tts
# usage: voice.py <work-dir with plan.json>  (edge-tts, ar-SA-HamedNeural, one mp3 per scene in vo/)
d = sys.argv[1]; plan = json.load(open(os.path.join(d, "plan.json")))
os.makedirs(os.path.join(d, "vo"), exist_ok=True)
async def main():
    for i, s in enumerate(plan["scenes"]):
        out = os.path.join(d, "vo", "%02d.mp3" % i)
        if os.path.exists(out) and os.path.getsize(out) > 5000: continue
        for a in range(4):
            try:
                await edge_tts.Communicate(s["t"], "ar-SA-HamedNeural", rate="+4%").save(out); break
            except Exception as e:
                print("retry", i, e); await asyncio.sleep(5)
        print("vo", i, flush=True)
asyncio.run(main())
