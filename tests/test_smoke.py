from scsim.__main__ import main


def test_backend_import(capsys):
    main()
    assert "imported successfully" in capsys.readouterr().out
