#!/usr/bin/env python3
"""Long-form (16:9) Tokyo 503 video from plan.json + img/NN.jpg + vo/NN.mp3.

Per scene: Ken Burns on the still for the narration length, 0.35 s fades; sentence captions (HarfBuzz shaping) timed
by character share inside the scene; a chapter title on scene 0; music bed ducked under the voice; -14 LUFS.
usage: assemble.py <dir> <music.mp3> <out.mp4>
"""
import json, os, re, subprocess, sys

d, music, out = sys.argv[1:4]
plan = json.load(open(os.path.join(d, "plan.json")))
# VERTICAL=1 makes a 1080x1920 short from the same inputs (captions and title moved into the phone-safe area)
VERT = os.environ.get("VERTICAL") == "1"
W, H, FPS, PAD = (1080, 1920, 30, 0.35) if VERT else (1920, 1080, 30, 0.35)
SUB_MV, TITLE_MV, SUB_FS = (560, 300, 62) if VERT else (70, 90, 54)
work = os.path.join(d, "work"); os.makedirs(work, exist_ok=True)


def dur(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                                capture_output=True, text=True).stdout.strip())


def ts(t):
    h, r = divmod(t, 3600); m, s = divmod(r, 60)
    return "%d:%02d:%05.2f" % (h, m, s)


clips, events, t0 = [], [], 0.0
for i, s in enumerate(plan["scenes"]):
    vo, img = os.path.join(d, "vo", "%02d.mp3" % i), os.path.join(d, "img", "%02d.jpg" % i)
    L = dur(vo) + PAD
    n = int(round(L * FPS))
    clip = os.path.join(work, "c%02d.mp4" % i)
    zin = i % 2 == 0   # alternate push-in / pull-out so cuts feel alive
    z = "min(1.0+0.10*on/%d,1.10)" % n if zin else "max(1.10-0.10*on/%d,1.0)" % n
    vf = ("scale=%d:-2,zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=%d:s=%dx%d:fps=%d,"
          "fade=t=in:st=0:d=0.35,fade=t=out:st=%.2f:d=0.35,format=yuv420p" % (2 * W, z, n, W, H, FPS, max(L - 0.35, 0)))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", img, "-i", vo, "-filter_complex",
                    "[0:v]%s[v];[1:a]apad=pad_dur=%.2f[a]" % (vf, PAD), "-map", "[v]", "-map", "[a]", "-t", "%.3f" % L,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
                    clip], check=True)
    clips.append(clip)
    parts = [p.strip() for p in re.split(r"(?<=[\.\!\؟\?،,])\s+", s["t"]) if p.strip()]
    # merge very short fragments so a caption line stays readable
    lines = []
    for p in parts:
        if lines and (len(lines[-1]) < 28 or len(p) < 14):
            lines[-1] += " " + p
        else:
            lines.append(p)
    wj = os.path.join(d, "vo", "%02d.words.json" % i)
    words = json.load(open(wj)) if os.path.exists(wj) else []
    if words:
        # word timings from align.py: a line ends at punctuation or about 38 characters, shown from its first word
        # until the next line starts (no gap, no early caption)
        groups, cur = [], []
        for w in words:
            cur.append(w)
            text = " ".join(x[0] for x in cur)
            if re.search(r"[\.\!\؟\?،,]$", w[0]) and len(text) >= 14 or len(text) >= 38:
                groups.append(cur); cur = []
        if cur:
            groups.append(cur)
        for k, g in enumerate(groups):
            a = t0 + g[0][1]
            b = t0 + (groups[k + 1][0][1] if k + 1 < len(groups) else min(g[-1][2] + 0.3, L))
            events.append((a, b, " ".join(x[0] for x in g)))
    else:
        total = sum(len(x) for x in lines) or 1
        speak = L - PAD
        c = t0
        for ln in lines:
            span = speak * len(ln) / total
            events.append((c, c + span, ln))
            c += span
    t0 += L

ass = os.path.join(work, "subs.ass")
with open(ass, "w", encoding="utf-8") as f:
    f.write("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 0\n\n" % (W, H))
    f.write("[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n")
    f.write("Style: Sub,Noto Sans Arabic,%d,&H00FFFFFF,&H00FFFFFF,&H64000000,&H64000000,-1,0,0,0,100,100,0,0,3,14,0,2,%d,%d,%d,-1\n"
            % (SUB_FS, 90 if VERT else 160, 90 if VERT else 160, SUB_MV))
    f.write("Style: Title,Noto Sans Arabic,86,&H0000D4FF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,6,3,8,80,80,%d,-1\n\n"
            % TITLE_MV)
    f.write("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    f.write("Dialogue: 1,%s,%s,Title,,0,0,0,,{\\fad(300,400)}%s\n" % (ts(0.2), ts(6.0), plan["title"]))
    for a, b, ln in events:
        f.write("Dialogue: 0,%s,%s,Sub,,0,0,0,,%s\n" % (ts(a), ts(b), ln.replace("\n", " ")))

lst = os.path.join(work, "list.txt")
open(lst, "w").write("".join("file '%s'\n" % os.path.abspath(c) for c in clips))
joined = os.path.join(work, "joined.mp4")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined], check=True)
T = dur(joined)
fc = ("[0:v]ass=%s:shaping=complex,drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
      "text='Tokyo 503':fontsize=34:fontcolor=0xFFD400:borderw=3:bordercolor=black@0.8:x=w-tw-40:y=%d[v];"
      "[1:a]aloop=loop=-1:size=2e9,atrim=0:%.2f,volume=0.10,afade=t=in:d=2,afade=t=out:st=%.2f:d=3[m];"
      "[0:a][m]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=400[mx];"
      "[0:a][mx]amix=inputs=2:duration=first:weights='1 1',loudnorm=I=-14:TP=-1.5:LRA=11[a]") % (ass, 160 if VERT else 36, T, max(T - 3, 0))
# sidechain needs the voice twice: split it
fc = fc.replace("[0:a][m]sidechaincompress", "[0:a]asplit=2[vo1][vo2];[m][vo1]sidechaincompress").replace(
    "[0:a][mx]amix", "[vo2][mx]amix")
mixed = os.path.join(work, "mixed.mp4")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", joined, "-i", music, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "192k", mixed], check=True)
# second loudness pass: one-pass loudnorm lands near -15.2, so measure and apply linearly to hit -14
meas = subprocess.run(["ffmpeg", "-hide_banner", "-i", mixed, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
                       "-f", "null", "-"], capture_output=True, text=True).stderr
m = json.loads(meas[meas.rindex("{"):meas.rindex("}") + 1])
ln = ("loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:measured_I=%s:measured_TP=%s:measured_LRA=%s:measured_thresh=%s:"
      "offset=%s,aresample=48000" % (m["input_i"], m["input_tp"], m["input_lra"], m["input_thresh"], m["target_offset"]))
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", mixed, "-c:v", "copy", "-af", ln, "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", out], check=True)
# subtitles for YouTube / CapCut next to the video (SRT uses comma milliseconds)
def srt_ts(t):
    h, r = divmod(t, 3600); mi, se = divmod(r, 60)
    return "%02d:%02d:%06.3f" % (h, mi, se)
with open(os.path.splitext(out)[0] + ".srt", "w", encoding="utf-8") as f:
    for k, (a, b, ln_) in enumerate(events, 1):
        f.write("%d\n%s --> %s\n%s\n\n" % (k, srt_ts(a).replace(".", ","), srt_ts(b).replace(".", ","), ln_))
print("done %s %.1fs" % (out, dur(out)))
