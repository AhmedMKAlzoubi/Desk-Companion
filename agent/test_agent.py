"""Run: python test_agent.py  (no device needed)"""
import json
import os
import tempfile
import time

from desk_agent import ClaudeTranscript, art_messages, clean, media_kind, ribbon_message


def test_transcript():
    def asst(mid, blocks, stop, out, ts):
        return {"type": "assistant", "timestamp": ts, "message": {
            "id": mid, "content": blocks, "stop_reason": stop,
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 0,
                      "output_tokens": out}}}
    plan = {"type": "tool_use", "name": "mcp__ccd_turn__update_plan",
            "input": {"items": [{"content": "A", "status": "in_progress"}, {"content": "B", "status": "pending"},
                                {"content": "C", "status": "pending"}]}}
    lines = [
        {"type": "user", "timestamp": "2026-12-08T10:00:00Z", "message": {"content": "old task"}},
        {"type": "user", "timestamp": "2026-12-08T10:01:00Z",
         "message": {"content": [{"type": "text", "text": "<system-reminder>x</system-reminder>"},
                                 {"type": "text", "text": "Build the thing\nmore"}]}},
        asst("m1", [plan], "tool_use", 50, "2026-12-08T10:01:05Z"),
        asst("m1", [plan], "tool_use", 50, "2026-12-08T10:01:05Z"),  # same message split in two: count once
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
        asst("m2", [{"type": "tool_use", "name": "update_plan", "input": {"advance": True}}], "tool_use", 20,
             "2026-12-08T10:02:00Z"),
        asst("m3", [{"type": "text", "text": "done"}], "end_turn", 5, "2026-12-08T10:03:00Z"),
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(json.dumps(l) for l in lines) + "\n")
        f.write('{"type": "assistant", "partial')  # half-written line must wait
    tr = ClaudeTranscript(f.name)
    tr.poll()
    m = tr.message(time.time(), 10**6)
    os.unlink(f.name)
    assert m["title"] == "Build the thing", m
    assert m["out"] == 75, m                       # 50 (once) + 20 + 5
    assert m["ctx"] == 1010 and m["tot"] == 3 * 1010 + 75, m
    assert (m["pd"], m["pt"], m["step"]) == (1, 3, "B"), m
    assert m["st"] == "done" and m["el"] == 120, m


def test_ribbon():
    now = time.time()
    items = [
        {"id": "a", "text": "Watch reel", "dueAt": (now - 60) * 1000},
        {"id": "b", "text": "Later", "dueAt": (now + 3600) * 1000},
        {"id": "c", "text": "On startup", "dueAt": None},
        {"id": "d", "text": "gone", "dueAt": None, "deleted": True},
        {"id": "e", "text": "ticked", "dueAt": now * 1000, "done": True},
    ]
    msg, due = ribbon_message(items, now)
    assert due == {"a", "c"}, due
    assert [x["x"] for x in msg["due"]] == ["On startup", "Watch reel"], msg
    assert [x["x"] for x in msg["up"]] == ["Later"], msg


def test_text():
    assert clean("“Hi” — café …") == '"Hi" - café ...'
    assert clean("مرحبا") == "?????"
    msgs = art_messages("\n  /\\_/\\\n ( o.o )\n\n" + "x\n" * 20)
    assert msgs[0]["n"] == 23 and msgs[0]["l"][0] == "  /\\_/\\", msgs[0]
    assert sum(len(m["l"]) for m in msgs) == 23


def test_media_kind():
    assert media_kind("Spotify.exe", "x", []) == ("spotify", "Spotify")
    assert media_kind("Chrome", "Song", ["Song - YouTube - Google Chrome"]) == ("youtube", "YouTube")
    assert media_kind("Comet.FNMM", "Show", ["Show | Netflix - Comet"]) == ("netflix", "Netflix")
    assert media_kind("MSEdge", "a", ["other tab"]) == ("browser", "Edge")
    assert media_kind("vlc.exe", "a", []) == ("other", "VLC")



def test_lyrics():
    from desk_agent import parse_lrc, lyric_at, tail
    lines = parse_lrc("[ar:x]\n[00:01.00] one\n[00:04.50][01:00.00] two\n[00:08.00]\n")
    assert lines == [(1.0, "one"), (4.5, "two"), (8.0, ""), (60.0, "two")]
    assert lyric_at(lines, 0.5) == ("", "one", 0.5)
    assert lyric_at(lines, 5) == ("two", "", 3.0)        # "" = instrumental gap next
    assert lyric_at(lines, 61) == ("two", "", -1)
    assert tail("so much said before the words you can see now", 20) == "you can see now"


if __name__ == "__main__":
    test_transcript()
    test_ribbon()
    test_text()
    test_media_kind()
    test_lyrics()
    print("ok")
