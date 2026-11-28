from unittest.mock import Mock

import calculadora_terminal as terminal


def test_review_requires_confirmation_before_publishing(monkeypatch, capsys):
    github = Mock()
    github.get.side_effect = [
        {"artifacts": [{"name": "propuesta-gemini", "expired": False}]},
        {"jobs": [{"name": "validar", "conclusion": "success"}]},
    ]
    github.files.return_value = {
        "diagnostico.txt": "Un ajuste en el menú.",
        "propuesta.txt": "print('Menú')",
        "cambio.diff": "+print('Menú')",
    }
    workflow = Mock(return_value=321)
    answers = iter(["Aclara el menú", "n"])
    monkeypatch.setattr(terminal, "run_workflow", workflow)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    terminal.review(github, "app.py")
    workflow.assert_called_once_with(github, "correccion-ia.yml", {
        "archivo": "app.py", "solicitud": "Aclara el menú", "simulacion": "true",
    }, require_success=False)
    assert "Código propuesto" in capsys.readouterr().out
    github.call.assert_not_called()


def test_only_authorizes_pending_checks_for_selected_pr(monkeypatch):
    pr = {"number": 7, "head": {"ref": "gemini/correccion-1", "sha": "a" * 40}}
    github = Mock()
    github.get.return_value = {"workflow_runs": [
        {"id": 1, "path": ".github/workflows/test.yml", "conclusion": "action_required",
         "pull_requests": [{"number": 7}]},
        {"id": 2, "path": ".github/workflows/test.yml", "conclusion": "action_required",
         "pull_requests": [{"number": 8}]},
    ]}
    monkeypatch.setattr(terminal, "yes", lambda _: True)
    assert terminal.authorize_pending_checks(github, pr)
    github.call.assert_called_once_with("/actions/runs/1/approve", "POST")


def test_run_retries_transient_404_without_dispatching_again(monkeypatch):
    github = Mock()
    github.dispatch.return_value = {"id": 99, "url": "https://example.test/99"}
    github.get.side_effect = [
        terminal.GitHubError("Aún no disponible", status=404),
        {"status": "completed", "conclusion": "success"},
    ]
    monkeypatch.setattr(terminal.time, "sleep", lambda seconds: None)
    assert terminal.run_workflow(github, "test.yml", {}) == 99
    github.dispatch.assert_called_once_with("test.yml", "main", {})
    assert github.get.call_count == 2


def test_view_file_fetches_current_content_again(monkeypatch, capsys):
    github = Mock()
    github.get.side_effect = [
        {"encoding": "base64", "size": 9, "content": "cHJpbnQoMSkK"},
        {"encoding": "base64", "size": 9, "content": "cHJpbnQoMikK"},
    ]
    answers = iter(["1", "1", "1", "1", "0"])
    monkeypatch.setattr(terminal, "GitHub", lambda token: github)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    terminal.main()
    assert github.get.call_count == 2
    github.get.assert_called_with("/contents/app.py", ref="main")
    output = capsys.readouterr().out
    assert "1  print(1)" in output and "1  print(2)" in output
