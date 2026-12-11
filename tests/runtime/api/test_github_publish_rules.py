import pytest

from eggie_api.domain.github_publish import (IGNORE_LINES, ignore_text, name_candidates,
                                             push_problem, secret_paths, valid_repo_name)


def test_ignore_text_creates_the_file_with_every_line():
    text = ignore_text(None)
    assert [line for line in text.splitlines() if not line.startswith("#")] == list(IGNORE_LINES)


def test_ignore_text_appends_only_missing_lines():
    text = ignore_text("node_modules\n.env")
    lines = text.splitlines()
    assert lines[:2] == ["node_modules", ".env"]
    assert lines.count(".env") == 1
    assert ".eggie/overlay.yml" in lines and "!.env.example" in lines


def test_ignore_text_is_none_when_complete():
    assert ignore_text("\n".join(IGNORE_LINES) + "\n") is None
    assert ignore_text("  " + "\n".join(IGNORE_LINES) + "  \n") is None


def test_secret_paths_finds_nested_env_files_but_not_examples():
    paths = ["apps/web/.env", ".env.local", ".env.example", "env.py", ".envrc",
             "docs/.env.sample", ".env.local", "src/x.env"]
    assert secret_paths(paths) == [".env.local", "apps/web/.env"]


@pytest.mark.parametrize("name, ok", [
    ("app", True), ("my-app_2.0", True), ("a" * 100, True), ("a" * 101, False),
    ("", False), (".", False), ("..", False), ("my app", False), ("a/b", False),
])
def test_repo_names(name, ok):
    assert valid_repo_name(name) is ok


def test_name_candidates_count_up_from_two():
    names = list(name_candidates("app"))
    assert names[:3] == ["app", "app-2", "app-3"] and names[-1] == "app-20"


@pytest.mark.parametrize("output, problem", [
    ("remote: error: GH001: Large files detected.", "too_big"),
    ("fatal: unable to access 'https://github.com/o/a.git/': Could not resolve host: github.com", "offline"),
    ("fatal: unable to access 'https://github.com/o/a.git/': Failed to connect", "offline"),
    ("! [rejected] main -> main (fetch first)", "other"),
])
def test_push_problem(output, problem):
    assert push_problem(output) == problem
