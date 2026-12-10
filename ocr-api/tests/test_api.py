from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path

import pytest
from ocr_contracts.tasks import TASK_APPRENDRE_CORRECTION, TASK_PROCESS_DOCUMENT

sys.path.insert(0, str(Path(__file__).parents[2] / "ocr-worker" / "tests"))
worker = pytest.importorskip("ocr_worker.traitement", reason="worker non installé")
from synthetique import facture_pdf

PDF = facture_pdf()
SHA = hashlib.sha256(PDF).hexdigest()
V1 = "/ocr/v1"


def declarer(client, data=PDF, **kw):
    corps = {"nom_fichier": "facture.pdf", "mime_type": "application/pdf",
             "taille_octets": len(data), "sha256": hashlib.sha256(data).hexdigest(), **kw}
    return client.post(f"{V1}/documents", json=corps)


def deposer(client, data=PDF):
    r = declarer(client, data)
    assert r.status_code == 201, r.text
    doc_id = r.json()["document"]["id"]
    r = client.put(f"{V1}/documents/{doc_id}/fichier", files={"fichier": ("f.pdf", data, "application/pdf")})
    assert r.status_code == 202, r.text
    return doc_id


def executer_worker(client, envoi, tmp_path):
    """Joue les tâches envoyées avec le vrai code du worker (base et stockage partagés)."""
    from conftest import URL
    from ocr_contracts.tasks import ApprendreCorrectionPayload, ProcessDocumentPayload
    from ocr_worker.config import Settings
    from ocr_worker.storage import LocalStorage
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    settings = Settings(storage_backend="local", local_storage_root=tmp_path, precharger_modeles=False)
    eng = create_engine(URL)
    deps = worker.Dependances(settings=settings, storage=LocalStorage(settings),
                              sessions=sessionmaker(eng, expire_on_commit=False))
    resultats = []
    for nom, charge in envoi.envois:
        if nom == TASK_PROCESS_DOCUMENT:
            resultats.append(worker.traiter(ProcessDocumentPayload.model_validate(charge), deps))
        elif nom == TASK_APPRENDRE_CORRECTION:
            resultats.append(worker.apprendre_correction(ApprendreCorrectionPayload.model_validate(charge), deps))
    envoi.envois.clear()
    eng.dispose()
    return resultats


def lire(client, doc_id):
    r = client.get(f"{V1}/documents/{doc_id}")
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == f'"{r.json()["version"]}"'
    return r.json()


def test_parcours_complet(client, envoi, tmp_path):
    doc_id = deposer(client)
    assert lire(client, doc_id)["statut"] == "EN_FILE"
    ((nom, charge),) = envoi.envois
    assert nom == TASK_PROCESS_DOCUMENT and charge["societe_matricule"] == "7654321BAM000"

    executer_worker(client, envoi, tmp_path)
    doc = lire(client, doc_id)
    assert doc["statut"] == "VALIDE_AUTO" and doc["anomalies"] == []
    assert doc["valeurs"]["total_ttc"] == "1190.780"  # montants en chaînes
    assert doc["extraction"]["total_ttc"]["bbox"]["page"] == 1
    image = client.get(doc["pages"][0]["url_image"])
    assert image.status_code == 200 and image.content[:3] == b"\xff\xd8\xff"
    assert client.get(doc["url_original"]).content == PDF
    blocs = client.get(f"{V1}/documents/{doc_id}/ocr").json()["blocs"]
    assert any(b["texte"] == "1 190,780" and b["bbox"]["page"] == 1 for b in blocs)

    r = client.post(f"{V1}/documents/{doc_id}/valider", json={}, headers={"If-Match": f'"{doc["version"]}"'})
    assert r.status_code == 200, r.text
    valide = r.json()
    assert valide["statut"] == "VALIDE" and valide["valide_le"] and not valide["validation_forcee"]
    ((nom, charge),) = envoi.envois
    assert nom == TASK_APPRENDRE_CORRECTION and "total_ttc" in charge["zones"]
    (appris,) = executer_worker(client, envoi, tmp_path)
    assert appris["appris"] and appris["zones"] >= 10


def test_correction_revalidation_et_forcage(client, envoi, tmp_path):
    doc_id = deposer(client)
    executer_worker(client, envoi, tmp_path)
    doc = lire(client, doc_id)
    valeurs = doc["valeurs"] | {"total_ttc": "1191.780"}  # le comptable se trompe

    url = f"{V1}/documents/{doc_id}/correction"
    assert client.put(url, json={"valeurs": valeurs}).status_code == 428
    r = client.put(url, json={"valeurs": valeurs}, headers={"If-Match": '"999"'})
    assert r.status_code == 412 and r.json()["detail"]["code"] == "VERSION_PERIMEE"

    r = client.put(url, json={"valeurs": valeurs}, headers={"If-Match": f'"{doc["version"]}"'})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["statut"] == "A_VERIFIER" and res["ecart_ttc"] == "-1.000"
    assert [a["code"] for a in res["anomalies"]] == ["EQUILIBRE_TTC"]
    assert res["version"] == doc["version"] + 1
    assert lire(client, doc_id)["total_ttc"] == "1191.780"

    valider = f"{V1}/documents/{doc_id}/valider"
    entete = {"If-Match": f'"{res["version"]}"'}
    r = client.post(valider, json={}, headers=entete)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "ANOMALIES_BLOQUANTES"
    assert r.json()["detail"]["anomalies"][0]["code"] == "EQUILIBRE_TTC"
    r = client.post(valider, json={"forcer": True}, headers=entete)
    assert r.json()["detail"]["code"] == "MOTIF_REQUIS"
    r = client.post(valider, json={"forcer": True, "motif": "Arrondi du fournisseur, vérifié sur papier"},
                    headers=entete)
    assert r.status_code == 200, r.text
    assert r.json()["validation_forcee"] and r.json()["motif_forcage"].startswith("Arrondi")
    # TTC corrigé sans zone désignée : l'ancienne zone n'est PAS apprise.
    ((_, charge),) = envoi.envois
    assert "total_ttc" not in charge["zones"] and "total_ht" in charge["zones"]


def test_zone_designee_par_le_comptable(client, envoi, tmp_path):
    doc_id = deposer(client)
    executer_worker(client, envoi, tmp_path)
    doc = lire(client, doc_id)
    zone = {"page": 1, "x0": 0.7, "y0": 0.49, "x1": 0.81, "y1": 0.51}
    r = client.post(f"{V1}/documents/{doc_id}/valider", json={"zones": {"total_ttc": zone}},
                    headers={"If-Match": f'"{doc["version"]}"'})
    assert r.status_code == 200
    ((_, charge),) = envoi.envois
    assert charge["zones"]["total_ttc"] == zone


def test_doublons_de_fichier(client):
    r1 = declarer(client)
    assert r1.status_code == 201 and r1.json()["depot"] is None  # stockage local : dépôt via l'API
    r2 = declarer(client)
    assert r2.status_code == 200 and r2.json()["existant"]
    assert r2.json()["document"]["id"] == r1.json()["document"]["id"]
    doc_id = r1.json()["document"]["id"]
    client.put(f"{V1}/documents/{doc_id}/fichier", files={"fichier": ("f.pdf", PDF, "application/pdf")})
    r3 = declarer(client)
    assert r3.status_code == 409
    assert r3.json()["detail"] == {"code": "FICHIER_DEJA_DEPOSE", "message": "Ce fichier a déjà été déposé",
                                   "document_id": doc_id}


def test_controles_du_fichier(client):
    assert declarer(client, taille_octets=2 * 1024 * 1024).status_code == 413
    autre = PDF + b"%modifie"
    doc_id = declarer(client, autre).json()["document"]["id"]
    r = client.put(f"{V1}/documents/{doc_id}/fichier", files={"fichier": ("f.pdf", PDF + b"%autre!!", "application/pdf")})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "FICHIER_DIFFERENT"
    faux = b"GIF89a" + b"\0" * 100
    doc_id = declarer(client, faux).json()["document"]["id"]
    r = client.put(f"{V1}/documents/{doc_id}/fichier", files={"fichier": ("f.pdf", faux, "application/pdf")})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "TYPE_INCOHERENT"


def test_depot_direct_verifie_le_contenu(client, envoi):
    """Chemin « URL présignée » : le client a écrit dans le stockage lui-même."""
    data = PDF + b"%direct"
    r = declarer(client, data)
    doc = r.json()["document"]
    url = f"{V1}/documents/{doc['id']}/depot-termine"
    from ocr_contracts.storage_keys import original_key

    cle = original_key(client.societe_id, uuid.UUID(doc["id"]), "pdf")
    assert client.post(url).json()["detail"]["code"] == "FICHIER_ABSENT"
    client.stockage.put_bytes(cle, data[:-1] + b"X", "application/pdf")  # fichier altéré
    r = client.post(url)
    assert r.status_code == 422 and not client.stockage.exists(cle)  # objet supprimé
    client.stockage.put_bytes(cle, data, "application/pdf")
    envoi.en_panne = True
    r = client.post(url, json={"use_llm": True})
    assert r.status_code == 503 and lire(client, doc["id"])["statut"] == "EN_FILE"
    envoi.en_panne = False
    r = client.post(url, json={"use_llm": True})  # rappel après panne : la tâche part
    assert r.status_code == 202 and envoi.envois[-1][1]["use_llm"] is True


def test_isolation_entre_societes(client):
    doc_id = declarer(client).json()["document"]["id"]
    autre = {"X-Societe-Id": str(uuid.uuid4())}
    assert client.get(f"{V1}/documents/{doc_id}", headers=autre).status_code == 404
    assert client.delete(f"{V1}/documents/{doc_id}", headers=autre | {"If-Match": '"1"'}).status_code == 404
    assert client.get(f"{V1}/documents", headers=autre).json()["elements"] == []
    sans = client.get(f"{V1}/documents", headers={"X-Societe-Id": ""})
    assert sans.status_code in (401, 422)


def test_relancer_rouvrir_supprimer(client, envoi, tmp_path):
    doc_id = deposer(client)
    executer_worker(client, envoi, tmp_path)
    doc = lire(client, doc_id)
    r = client.post(f"{V1}/documents/{doc_id}/relancer", json={"use_llm": True},
                    headers={"If-Match": f'"{doc["version"]}"'})
    assert r.status_code == 202 and r.json()["statut"] == "EN_FILE"
    assert envoi.envois[-1][1]["use_llm"] is True
    executer_worker(client, envoi, tmp_path)
    doc = lire(client, doc_id)
    assert doc["statut"] == "VALIDE_AUTO" and doc["tentatives"] == 2

    v = client.post(f"{V1}/documents/{doc_id}/valider", json={}, headers={"If-Match": f'"{doc["version"]}"'}).json()
    envoi.envois.clear()
    r = client.delete(f"{V1}/documents/{doc_id}", headers={"If-Match": f'"{v["version"]}"'})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "CONSERVATION_LEGALE"
    r = client.post(f"{V1}/documents/{doc_id}/rouvrir", headers={"If-Match": f'"{v["version"]}"'})
    assert r.status_code == 200 and r.json()["statut"] == "A_VERIFIER" and r.json()["valide_le"] is None
    r = client.delete(f"{V1}/documents/{doc_id}", headers={"If-Match": f'"{r.json()["version"]}"'})
    assert r.status_code == 204
    assert client.get(f"{V1}/documents/{doc_id}").status_code == 404
    assert not [f for f in Path(tmp_path).rglob("*") if f.is_file() and doc_id in str(f)]


def test_liste_pagination_et_compteurs(client, envoi):
    ids = [declarer(client, PDF + f"%{i}".encode()).json()["document"]["id"] for i in range(5)]
    vus, curseur = [], None
    while True:
        params = {"limite": 2} | ({"curseur": curseur} if curseur else {})
        page = client.get(f"{V1}/documents", params=params).json()
        vus += [d["id"] for d in page["elements"]]
        curseur = page["curseur_suivant"]
        if not curseur:
            break
    assert vus == ids[::-1]
    deposer(client, PDF + b"%en-file")
    compteurs = client.get(f"{V1}/documents/compteurs").json()
    assert compteurs == {"EN_ATTENTE_FICHIER": 5, "EN_FILE": 1}
    filtre = client.get(f"{V1}/documents", params={"statut": "EN_FILE"}).json()
    assert len(filtre["elements"]) == 1
    assert client.get(f"{V1}/documents", params={"curseur": "n'importe quoi"}).status_code == 400
