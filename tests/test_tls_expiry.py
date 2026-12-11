import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check-tls-expiry.sh"


@pytest.mark.parametrize(
    ("days", "code", "status"),
    [(1, 1, "renewal_due"), (30, 0, "valid_window"), (None, 2, "unknown")],
)
def test_certificate_expiry_reports_only_status_and_date(tmp_path, days, code, status):
    shell = shutil.which("sh")
    openssl = shutil.which("openssl")
    if not shell or not openssl:
        pytest.skip("Requires a POSIX shell and OpenSSL")
    certificate = tmp_path / "synthetic.pem"
    if days is not None:
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                str(days),
                "-subj",
                "/CN=synthetic.invalid",
                "-keyout",
                str(tmp_path / "synthetic-key.pem"),
                "-out",
                str(certificate),
            ],
            capture_output=True,
            check=True,
            timeout=10,
        )
    result = subprocess.run(
        [shell, SCRIPT.as_posix(), certificate.as_posix()],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == code
    lines = result.stdout.splitlines()
    assert lines[0] == f"tls_certificate_status={status}"
    if days is None:
        assert len(lines) == 1
    else:
        assert len(lines) == 2 and lines[1].startswith("notAfter=")
    assert not result.stderr
