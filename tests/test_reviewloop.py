import json

from kankan import reviewloop


def test_agy_session_discovered_from_nested_result(tmp_path):
    session = "d2411f69-6c47-4daf-a3b6-a60fe512cd12"
    folder = tmp_path / "1"
    folder.mkdir()
    (folder / "output.log").write_text(json.dumps({"event": "result", "result": {
        "conversation_id": session, "status": "SUCCESS", "response": "review"}}) + "\n")
    conversation = {"session": None, "kept": True, "folder": 1, "harness": "agy", "lead_session": None}
    assert reviewloop._find_session(tmp_path, conversation) == session
    assert conversation["session"] == session


def test_agy_resume_uses_recorded_home(tmp_path):
    store = tmp_path / ".gemini" / "antigravity-cli"
    assert reviewloop._store_env({"harness": "agy", "session_store": str(store)}) == [
        "env", f"HOME={tmp_path}"]
