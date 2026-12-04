from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize('email_mode', [False, True])
def test_launch_login_mode(monkeypatch, capsys, tmp_path, email_mode):
    import app.live_demo.__main__ as cli
    import app.main
    import app.integration.config
    import app.integration.runtime
    import app.live_demo.routes
    import app.ml_dashboard.routes
    import uvicorn

    settings = SimpleNamespace(smtp_host='smtp.example.com', smtp_username='sender',
                               smtp_password='fixture', smtp_sender='sender@example.com')
    config = Mock(return_value=settings)
    runtime = Mock()
    application = object()
    def create(settings, runtime_factory):
        runtime_factory(None, settings)
        return application
    monkeypatch.setattr(cli, 'connect', lambda path: nullcontext(None))
    monkeypatch.setattr(cli, 'state', lambda *args: {})
    monkeypatch.setattr(cli.secrets, 'token_urlsafe', lambda n: 'terminal-fixture-token')
    monkeypatch.setattr(app.integration.config, 'RuntimeSettings', config)
    monkeypatch.setattr(app.integration.runtime, 'Runtime', runtime)
    monkeypatch.setattr(app.main, 'create_app', create)
    monkeypatch.setattr(app.live_demo.routes, 'install', Mock())
    monkeypatch.setattr(app.ml_dashboard.routes, 'install', Mock())
    server = Mock()
    monkeypatch.setattr(uvicorn, 'run', server)
    monkeypatch.setattr('sys.argv', ['live_demo', 'launch', '--database', str(tmp_path/'demo.db')]
                        + (['--email-login'] if email_mode else []))
    cli.main()
    assert config.call_args.kwargs['email_login'] is email_mode
    grants = runtime.call_args.kwargs['grants']
    assert len(grants) == (0 if email_mode else 1)
    output = capsys.readouterr().out
    assert ('terminal-fixture-token' in output) is (not email_mode)
    assert ('/login' in output) is email_mode
    assert server.call_args.kwargs['host'] == '127.0.0.1'


def test_email_launch_requires_sender(monkeypatch, capsys, tmp_path):
    import app.live_demo.__main__ as cli
    import app.integration.config
    import app.main
    monkeypatch.setattr(cli, 'connect', lambda path: nullcontext(None))
    monkeypatch.setattr(cli, 'state', lambda *args: {})
    monkeypatch.setattr(app.integration.config, 'RuntimeSettings', lambda **kwargs:
                        SimpleNamespace(smtp_host='', smtp_username='', smtp_password=None, smtp_sender=''))
    create = Mock()
    monkeypatch.setattr(app.main, 'create_app', create)
    monkeypatch.setattr('sys.argv', ['live_demo', 'launch', '--database', str(tmp_path/'demo.db'), '--email-login'])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert 'Email delivery is not configured' in capsys.readouterr().err
    create.assert_not_called()
