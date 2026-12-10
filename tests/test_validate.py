import shutil
import subprocess

import pytest

from app.validate import MB, check_platforms, summarize, validate_file


def probe(width=1080, height=1920, duration=30.0, size=20 * MB, vcodec="h264", acodec="aac",
          fps="30/1", container="mov,mp4,m4a,3gp,3g2,mj2", rotate=None):
    v = {"codec_type": "video", "codec_name": vcodec, "width": width, "height": height,
         "avg_frame_rate": fps}
    if rotate is not None:
        v["side_data_list"] = [{"side_data_type": "Display Matrix", "rotation": rotate}]
    streams = [v]
    if acodec:
        streams.append({"codec_type": "audio", "codec_name": acodec})
    return {"streams": streams, "format": {"format_name": container, "duration": str(duration), "size": str(size)}}


def check(**kw):
    return check_platforms(summarize(probe(**kw)))


def test_vertical_30s_passes_everywhere():
    r = check()
    assert all(r[n]["ok"] for n in ("instagram", "youtube", "tiktok")), r
    assert not any(r[n]["warnings"] for n in r)


def test_horizontal_fails_shorts_only():
    r = check(width=1920, height=1080)
    assert not r["youtube"]["ok"]
    assert "horizontal" in r["youtube"]["errors"][0].lower()
    assert r["instagram"]["ok"] and r["tiktok"]["ok"]
    assert r["instagram"]["warnings"]  # aviso: no es 9:16


def test_four_minutes_fails_shorts_passes_others():
    r = check(duration=240)
    assert not r["youtube"]["ok"]
    assert r["instagram"]["ok"] and r["tiktok"]["ok"]


def test_over_300mb_fails_instagram():
    r = check(size=301 * MB)
    assert not r["instagram"]["ok"]
    assert "300 MB" in r["instagram"]["errors"][0]
    assert r["youtube"]["ok"] and r["tiktok"]["ok"]


def test_phone_rotation_metadata_counts_as_vertical():
    r = check(width=1920, height=1080, rotate=-90)
    assert r["youtube"]["ok"]


def test_bad_codecs_and_fps():
    r = check(vcodec="mpeg4", acodec="mp3", fps="15/1")
    assert not r["instagram"]["ok"]
    assert len(r["instagram"]["errors"]) == 3
    assert not r["tiktok"]["ok"]


def test_tiktok_custom_max_duration():
    info = summarize(probe(duration=120))
    assert not check_platforms(info, tiktok_max_seconds=60)["tiktok"]["ok"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg no instalado")
def test_real_ffprobe_on_generated_clip(tmp_path):
    out = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=360x640:rate=30",
                    "-f", "lavfi", "-i", "sine", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(out)], check=True)
    result = validate_file(out)
    assert result["info"]["width"] == 360 and result["info"]["height"] == 640
    assert all(result["platforms"][n]["ok"] for n in ("instagram", "youtube", "tiktok"))
