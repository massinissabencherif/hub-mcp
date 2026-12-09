import pytest

from hub_mcp.masquage import LIMITE_DETAIL, MASQUE, MASQUE_ENV, masquer, masquer_detail


@pytest.mark.parametrize(
    "secret",
    [
        "sk-abcdefghijklmnopqrstuvwx",
        "ghp_" + "a" * 36,
        "github_pat_" + "b" * 30,
        "AKIAABCDEFGHIJKLMNOP",
        "Bearer eyJhbGciOi.xyz",
        "password=hunter22",
        "token: abc123def",
        "api_key=zzz999",
    ],
)
def test_secret_masque(secret):
    resultat = masquer(f"avant {secret} après")
    assert secret not in resultat
    assert MASQUE in resultat
    assert resultat.startswith("avant ") and resultat.endswith(" après")


def test_cle_privee_masquee():
    texte = (
        "début\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\nAAAABG5vbmU=\n"
        "-----END OPENSSH PRIVATE KEY-----\nfin"
    )
    resultat = masquer(texte)
    assert "b3BlbnNzaC1rZXktdjEAAAAA" not in resultat
    assert resultat == f"début\n{MASQUE}\nfin"


def test_port_non_masque():
    assert masquer("PORT=8765 python serveur.py") == "PORT=8765 python serveur.py"


def test_texte_ordinaire_intact():
    texte = "Lance les tests (pytest) dans ~/Desktop/labo-moniteur"
    assert masquer(texte) == texte


def test_detail_env():
    assert masquer_detail("cat .env.local") == MASQUE_ENV
    assert masquer_detail("vim /srv/app/.env") == MASQUE_ENV


def test_detail_sans_env_non_masque():
    assert masquer_detail("python environnement.py") == "python environnement.py"


def test_detail_masque_puis_tronque():
    assert len(masquer_detail("x" * 5000)) == LIMITE_DETAIL
    assert MASQUE in masquer_detail("token=abc123 " + "x" * 5000)


def test_detail_none():
    assert masquer_detail(None) is None


@pytest.mark.parametrize(
    "texte,secret",
    [
        ('token="abc123def"', "abc123def"),
        ("password = 'hunter22'", "hunter22"),
        ("api_key=`zzz999`", "zzz999"),
        ('export SECRET="un secret avec espaces"', "un secret avec espaces"),
    ],
)
def test_secret_entre_guillemets(texte, secret):
    resultat = masquer(texte)
    assert secret not in resultat
    assert MASQUE in resultat
