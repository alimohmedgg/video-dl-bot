import os, time
os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("STATE_FILE", "/tmp/vidbot-rt/state.json")
from vidbot import dl

def run(label, url, budget=45*1024*1024):
    t0 = time.time()
    try:
        info = dl.probe(url)
        sel, est, h = dl.choose(info, int(budget*0.95))
        d = f"/tmp/rt/{label}"
        path, _ = dl.download(url, sel, d)
        size = os.path.getsize(path)
        meta = dl.media_info(path)
        print(f"OK   {label}: {info.get('extractor_key')} dur={info.get('duration')} sel={sel} h={h} "
              f"size={dl.human(size)} meta={meta} {time.time()-t0:.0f}s")
        dl.cleanup(d)
    except Exception as e:
        print(f"FAIL {label}: {type(e).__name__}: {str(e)[:200]} ({time.time()-t0:.0f}s)")

run("direct_mp4", "https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/720/Big_Buck_Bunny_720_10s_1MB.mp4")
run("vimeo", "https://vimeo.com/76979871")
