"""Endpoints du module OCR (montés sous /ocr/v1 par convention).

Concurrence : chaque modification exige `If-Match: "<version>"` (version reçue
dans `ETag` / `version`). Version périmée -> 412 : recharger puis réessayer.
Erreurs : `{"detail": {"code": …, "message": …}}`.
"""

from __future__ import annotations

import base64
import binascii
import logging
import uuid
from datetime import datetime, timedelta
from typing import Annotated

from anyio import to_thread
from fastapi import (
    APIRouter,
    Body,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import RedirectResponse
from ocr_contracts.db.models import OcrDocument
from ocr_contracts.enums import Severite, StatutDocument, transition_autorisee
from ocr_contracts.storage_keys import document_prefix, original_key
from ocr_contracts.tasks import (
    TASK_APPRENDRE_CORRECTION,
    TASK_PROCESS_DOCUMENT,
    ApprendreCorrectionPayload,
    ProcessDocumentPayload,
)
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from ocr_api import service
from ocr_api.dependances import (
    Contexte,
    ContexteRequete,
    EnvoiDep,
    Session,
    SettingsDep,
    StockageDep,
)
from ocr_api.schemas import (
    EXTENSIONS,
    BlocTexte,
    Correction,
    CreationDocument,
    CreationReponse,
    Depot,
    DocumentDetail,
    DocumentResume,
    Erreur,
    LancementTraitement,
    PageDocument,
    PageDocuments,
    ResultatRevalidation,
    TexteOCR,
    Validation,
)

log = logging.getLogger(__name__)

routeur = APIRouter(tags=["OCR factures fournisseurs"])

REPONSES_ERREUR = {
    404: {"model": Erreur, "description": "Document inconnu (ou d'une autre société)"},
    409: {"model": Erreur, "description": "Statut incompatible avec l'action"},
    412: {"model": Erreur, "description": "Version périmée (If-Match)"},
    428: {"model": Erreur, "description": "If-Match requis"},
}
STATUTS_EDITABLES = frozenset({StatutDocument.VALIDE_AUTO, StatutDocument.A_VERIFIER})
TAILLE_BLOC = 1024 * 1024


def erreur(code_http: int, code: str, message: str, **extra: object) -> HTTPException:
    return HTTPException(code_http, {"code": code, "message": message, **extra})


IfMatch = Annotated[str | None, Header(description='Version attendue, ex. "3"')]


def version_attendue(if_match: str | None) -> int:
    if not if_match:
        raise erreur(428, "IF_MATCH_REQUIS", "En-tête If-Match requis (version du document)")
    brut = if_match.strip().removeprefix("W/").strip('"')
    if not brut.isdigit():
        raise erreur(400, "IF_MATCH_INVALIDE", "If-Match doit contenir la version, ex. \"3\"")
    return int(brut)


async def charger(session, ctx: ContexteRequete, document_id: uuid.UUID, verrou: bool = False) -> OcrDocument:
    requete = select(OcrDocument).where(
        OcrDocument.id == document_id, OcrDocument.societe_id == ctx.societe_id
    )
    if verrou:
        requete = requete.with_for_update()
    doc = (await session.execute(requete)).scalar_one_or_none()
    if doc is None:
        raise erreur(404, "DOCUMENT_INCONNU", "Document introuvable")
    return doc


def verifier_version(doc: OcrDocument, if_match: str | None) -> None:
    if doc.version != version_attendue(if_match):
        raise erreur(412, "VERSION_PERIMEE", "Le document a été modifié entre-temps : rechargez-le",
                     version=doc.version)


def verifier_transition(doc: OcrDocument, vers: StatutDocument) -> None:
    if not transition_autorisee(doc.statut, vers):
        raise erreur(409, "STATUT_INCOMPATIBLE",
                     f"Action impossible : document au statut {doc.statut.value}",
                     statut=doc.statut.value)


async def commit(session) -> None:
    try:
        await session.commit()
    except StaleDataError as exc:
        await session.rollback()
        raise erreur(412, "VERSION_PERIMEE", "Le document a été modifié entre-temps : rechargez-le") from exc


# --- représentation --------------------------------------------------------------------


def _url_page(request: Request, stockage, settings, doc: OcrDocument, image_key: str, numero: int) -> str:
    try:
        return stockage.presigned_get_url(image_key, settings.lecture_expiration_s)
    except NotImplementedError:
        return str(request.url_for("image_page", document_id=doc.id, numero=numero))


def resume(doc: OcrDocument) -> DocumentResume:
    return DocumentResume(
        id=doc.id, statut=doc.statut, nom_fichier=doc.nom_fichier, cree_le=doc.cree_le,
        fournisseur_matricule=doc.fournisseur_matricule, numero_facture=doc.numero_facture,
        date_facture=doc.date_facture, total_ttc=doc.total_ttc, confiance_min=doc.confiance_min,
        nb_anomalies=len(doc.anomalies or []), version=doc.version,
    )


def detail(request: Request, doc: OcrDocument, stockage, settings) -> DocumentDetail:
    valeurs = doc.correction or (doc.extraction.valeurs() if doc.extraction else None)
    url_original = None
    if doc.statut is not StatutDocument.EN_ATTENTE_FICHIER:
        try:
            url_original = stockage.presigned_get_url(doc.storage_key, settings.lecture_expiration_s)
        except NotImplementedError:
            url_original = str(request.url_for("fichier_original", document_id=doc.id))
    return DocumentDetail(
        **resume(doc).model_dump(),
        mime_type=doc.mime_type, taille_octets=doc.taille_octets, nb_pages=doc.nb_pages,
        tentatives=doc.tentatives, erreur=doc.erreur, anomalies=doc.anomalies or [],
        extraction=doc.extraction, correction=doc.correction, valeurs=valeurs,
        pages=[
            PageDocument(
                numero=p.numero, largeur_px=p.largeur_px, hauteur_px=p.hauteur_px,
                source_texte=p.source_texte,
                url_image=_url_page(request, stockage, settings, doc, p.image_key, p.numero),
            )
            for p in sorted(doc.pages, key=lambda p: p.numero)
        ],
        url_original=url_original, valide_le=doc.valide_le, valide_par=doc.valide_par,
        validation_forcee=doc.validation_forcee, motif_forcage=doc.motif_forcage,
    )


def avec_etag(response: Response, doc: OcrDocument) -> None:
    response.headers["ETag"] = f'"{doc.version}"'
    response.headers["Cache-Control"] = "no-store"


def _depot(doc: OcrDocument, stockage, settings) -> Depot | None:
    try:
        d = stockage.presigner_depot(doc.storage_key, doc.mime_type, doc.sha256,
                                     settings.depot_expiration_s)
    except NotImplementedError:
        return None
    return Depot(url=d.url, entetes=d.entetes,
                 expire_le=service.maintenant() + timedelta(seconds=settings.depot_expiration_s))


async def _lancer(envoi, doc: OcrDocument, ctx: ContexteRequete, use_llm: bool) -> None:
    payload = ProcessDocumentPayload(
        document_id=doc.id, societe_id=doc.societe_id, storage_key=doc.storage_key,
        mime_type=doc.mime_type, use_llm=use_llm, societe_matricule=ctx.societe_matricule,
    )
    try:
        await envoi.envoyer(TASK_PROCESS_DOCUMENT, payload.model_dump(mode="json"))
    except Exception as exc:
        log.exception("file de traitement injoignable", extra={"document_id": str(doc.id)})
        # Le document reste EN_FILE : rappeler l'endpoint renverra la tâche.
        raise erreur(503, "FILE_INDISPONIBLE",
                     "File de traitement momentanément indisponible, réessayez") from exc


# --- dépôt -----------------------------------------------------------------------------------


@routeur.post("/documents", status_code=201, response_model=CreationReponse,
              responses={**REPONSES_ERREUR, 413: {"model": Erreur}})
async def creer_document(
    corps: CreationDocument, request: Request, response: Response, ctx: Contexte,
    session: Session, stockage: StockageDep, settings: SettingsDep,
) -> CreationReponse:
    """Étape 1 du dépôt : déclare le fichier (empreinte SHA-256 calculée par le
    client) et reçoit une URL de dépôt direct vers le stockage."""
    if corps.taille_octets > settings.taille_max_octets:
        raise erreur(413, "FICHIER_TROP_GROS", f"Taille maximale : {settings.taille_max_mo} Mo")
    existant = (await session.execute(
        select(OcrDocument).where(OcrDocument.societe_id == ctx.societe_id,
                                  OcrDocument.sha256 == corps.sha256)
    )).scalar_one_or_none()
    if existant is not None:
        if existant.statut is StatutDocument.EN_ATTENTE_FICHIER:
            # Dépôt abandonné puis repris : nouvelle URL.
            response.status_code = 200
            avec_etag(response, existant)
            return CreationReponse(document=detail(request, existant, stockage, settings),
                                   depot=_depot(existant, stockage, settings), existant=True)
        raise erreur(409, "FICHIER_DEJA_DEPOSE", "Ce fichier a déjà été déposé",
                     document_id=str(existant.id))

    doc_id = uuid.uuid4()
    doc = OcrDocument(
        id=doc_id, societe_id=ctx.societe_id, statut=StatutDocument.EN_ATTENTE_FICHIER,
        nom_fichier=corps.nom_fichier, mime_type=corps.mime_type, taille_octets=corps.taille_octets,
        sha256=corps.sha256, storage_key=original_key(ctx.societe_id, doc_id, EXTENSIONS[corps.mime_type]),
        cree_par=ctx.utilisateur_id,
    )
    session.add(doc)
    try:
        await session.commit()
    except IntegrityError as exc:  # course entre deux dépôts du même fichier
        await session.rollback()
        raise erreur(409, "FICHIER_DEJA_DEPOSE", "Ce fichier a déjà été déposé") from exc
    await session.refresh(doc)
    avec_etag(response, doc)
    return CreationReponse(document=detail(request, doc, stockage, settings),
                           depot=_depot(doc, stockage, settings))


async def _mettre_en_file(session, doc: OcrDocument) -> None:
    verifier_transition(doc, StatutDocument.EN_FILE)
    doc.statut = StatutDocument.EN_FILE
    doc.erreur = None
    await commit(session)


@routeur.post("/documents/{document_id}/depot-termine", status_code=202,
              response_model=DocumentDetail, responses={**REPONSES_ERREUR, 422: {"model": Erreur}})
async def depot_termine(
    document_id: uuid.UUID, request: Request, response: Response, ctx: Contexte, session: Session,
    stockage: StockageDep, envoi: EnvoiDep, settings: SettingsDep,
    corps: Annotated[LancementTraitement | None, Body()] = None,
) -> DocumentDetail:
    """Étape 2 : le client a fini son PUT. On vérifie taille et SHA-256 de
    l'objet stocké, puis on lance le traitement. Idempotent : rappeler cet
    endpoint après un 503 renvoie la tâche."""
    corps = corps or LancementTraitement()
    doc = await charger(session, ctx, document_id, verrou=True)
    if doc.statut is StatutDocument.EN_ATTENTE_FICHIER:
        info = await to_thread.run_sync(stockage.info, doc.storage_key)
        if info is None:
            raise erreur(409, "FICHIER_ABSENT", "Aucun fichier reçu : refaire le dépôt")
        conforme = info.taille == doc.taille_octets
        if conforme:
            if info.sha256_b64:  # somme vérifiée par le stockage
                conforme = info.sha256_b64 == service.sha256_b64(doc.sha256)
            else:  # stockage sans somme : on relit l'objet
                data = await to_thread.run_sync(stockage.get_bytes, doc.storage_key)
                conforme = service.hash_hex(data) == doc.sha256
        if not conforme:
            await to_thread.run_sync(stockage.delete_prefix, document_prefix(doc.societe_id, doc.id))
            raise erreur(422, "FICHIER_DIFFERENT",
                         "Le fichier reçu ne correspond pas à l'empreinte déclarée : refaire le dépôt")
        await _mettre_en_file(session, doc)
    elif doc.statut is not StatutDocument.EN_FILE:
        raise erreur(409, "STATUT_INCOMPATIBLE", f"Document déjà au statut {doc.statut.value}",
                     statut=doc.statut.value)
    else:
        await session.commit()  # libère le verrou
    await _lancer(envoi, doc, ctx, corps.use_llm)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


@routeur.put("/documents/{document_id}/fichier", status_code=202, response_model=DocumentDetail,
             responses={**REPONSES_ERREUR, 413: {"model": Erreur}, 422: {"model": Erreur}})
async def deposer_fichier(
    document_id: uuid.UUID, fichier: UploadFile, request: Request, response: Response,
    ctx: Contexte, session: Session, stockage: StockageDep, envoi: EnvoiDep, settings: SettingsDep,
    use_llm: Annotated[bool, Query()] = False,
) -> DocumentDetail:
    """Dépôt via l'API (multipart) : stockage sans URL présignée, ou réseau
    mobile ne joignant pas le bucket. Mêmes contrôles que le dépôt direct."""
    doc = await charger(session, ctx, document_id)
    if doc.statut is not StatutDocument.EN_ATTENTE_FICHIER:
        raise erreur(409, "STATUT_INCOMPATIBLE", f"Document déjà au statut {doc.statut.value}")
    await session.commit()  # pas de transaction ouverte pendant la lecture du corps
    morceaux, taille = [], 0
    while bloc := await fichier.read(TAILLE_BLOC):
        taille += len(bloc)
        if taille > min(settings.taille_max_octets, doc.taille_octets):
            raise erreur(413, "FICHIER_TROP_GROS", "Fichier plus gros que déclaré ou que la limite")
        morceaux.append(bloc)
    data = b"".join(morceaux)
    if taille != doc.taille_octets or service.hash_hex(data) != doc.sha256:
        raise erreur(422, "FICHIER_DIFFERENT", "Le fichier ne correspond pas à l'empreinte déclarée")
    if not service.signature_valide(doc.mime_type, data[:16]):
        raise erreur(422, "TYPE_INCOHERENT", f"Le contenu n'est pas un fichier {doc.mime_type}")
    await to_thread.run_sync(stockage.put_bytes, doc.storage_key, data, doc.mime_type)
    doc = await charger(session, ctx, document_id, verrou=True)
    if doc.statut is StatutDocument.EN_ATTENTE_FICHIER:
        await _mettre_en_file(session, doc)
    else:
        await session.commit()
    await _lancer(envoi, doc, ctx, use_llm)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


# --- lecture ---------------------------------------------------------------------------------


def _curseur(doc: OcrDocument) -> str:
    return base64.urlsafe_b64encode(f"{doc.cree_le.isoformat()}|{doc.id}".encode()).decode()


def _lire_curseur(curseur: str) -> tuple[datetime, uuid.UUID]:
    try:
        cree_le, ident = base64.urlsafe_b64decode(curseur.encode()).decode().split("|")
        return datetime.fromisoformat(cree_le), uuid.UUID(ident)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise erreur(400, "CURSEUR_INVALIDE", "Curseur de pagination invalide") from exc


@routeur.get("/documents", response_model=PageDocuments)
async def lister_documents(
    ctx: Contexte, session: Session,
    statut: Annotated[list[StatutDocument] | None, Query()] = None,
    fournisseur_matricule: Annotated[str | None, Query(max_length=13)] = None,
    limite: Annotated[int, Query(ge=1, le=100)] = 50,
    curseur: Annotated[str | None, Query()] = None,
) -> PageDocuments:
    """Documents de la société, du plus récent au plus ancien (pagination par curseur)."""
    requete = select(OcrDocument).where(OcrDocument.societe_id == ctx.societe_id)
    if statut:
        requete = requete.where(OcrDocument.statut.in_(statut))
    if fournisseur_matricule:
        requete = requete.where(OcrDocument.fournisseur_matricule == fournisseur_matricule)
    if curseur:
        requete = requete.where(
            tuple_(OcrDocument.cree_le, OcrDocument.id) < tuple_(*_lire_curseur(curseur))
        )
    requete = requete.order_by(OcrDocument.cree_le.desc(), OcrDocument.id.desc()).limit(limite + 1)
    docs = list((await session.execute(requete)).scalars().all())
    suivant = _curseur(docs[limite - 1]) if len(docs) > limite else None
    return PageDocuments(elements=[resume(d) for d in docs[:limite]], curseur_suivant=suivant)


@routeur.get("/documents/compteurs", response_model=dict[StatutDocument, int])
async def compter_documents(ctx: Contexte, session: Session) -> dict[StatutDocument, int]:
    """Nombre de documents par statut (badges de l'interface)."""
    lignes = await session.execute(
        select(OcrDocument.statut, func.count())
        .where(OcrDocument.societe_id == ctx.societe_id)
        .group_by(OcrDocument.statut)
    )
    return {s: n for s, n in lignes.all()}


@routeur.get("/documents/{document_id}", response_model=DocumentDetail, responses=REPONSES_ERREUR)
async def lire_document(
    document_id: uuid.UUID, request: Request, response: Response, ctx: Contexte,
    session: Session, stockage: StockageDep, settings: SettingsDep,
) -> DocumentDetail:
    doc = await charger(session, ctx, document_id)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


@routeur.get("/documents/{document_id}/ocr", response_model=TexteOCR, responses=REPONSES_ERREUR)
async def texte_ocr(document_id: uuid.UUID, response: Response, ctx: Contexte, session: Session) -> TexteOCR:
    doc = await charger(session, ctx, document_id)
    if doc.raw_ocr is None:
        raise erreur(409, "PAS_ENCORE_LU", "Le document n'a pas encore été lu")
    response.headers["Cache-Control"] = "private, max-age=3600"
    return TexteOCR(blocs=[
        BlocTexte(page=p.numero, texte=b.texte, confiance=b.confiance, bbox=b.bbox)
        for p in doc.raw_ocr.pages for b in p.blocs
    ])


async def _servir(stockage, cle: str, mime: str, settings) -> Response:
    try:
        url = stockage.presigned_get_url(cle, settings.lecture_expiration_s)
        return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})
    except NotImplementedError:
        data = await to_thread.run_sync(stockage.get_bytes, cle)
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=300"})


@routeur.get("/documents/{document_id}/pages/{numero}/image", name="image_page",
             response_class=Response, responses=REPONSES_ERREUR)
async def image_page(document_id: uuid.UUID, numero: int, ctx: Contexte, session: Session,
                     stockage: StockageDep, settings: SettingsDep) -> Response:
    """Image redressée de la page (celle sur laquelle portent les bbox)."""
    doc = await charger(session, ctx, document_id)
    page = next((p for p in doc.pages if p.numero == numero), None)
    if page is None:
        raise erreur(404, "PAGE_INCONNUE", "Page introuvable")
    return await _servir(stockage, page.image_key, "image/jpeg", settings)


@routeur.get("/documents/{document_id}/original", name="fichier_original",
             response_class=Response, responses=REPONSES_ERREUR)
async def fichier_original(document_id: uuid.UUID, ctx: Contexte, session: Session,
                           stockage: StockageDep, settings: SettingsDep) -> Response:
    doc = await charger(session, ctx, document_id)
    if doc.statut is StatutDocument.EN_ATTENTE_FICHIER:
        raise erreur(409, "FICHIER_ABSENT", "Fichier pas encore déposé")
    return await _servir(stockage, doc.storage_key, doc.mime_type, settings)


# --- correction / validation ----------------------------------------------------------------


@routeur.put("/documents/{document_id}/correction", response_model=ResultatRevalidation,
             responses=REPONSES_ERREUR)
async def corriger(
    document_id: uuid.UUID, corps: Correction, response: Response, ctx: Contexte,
    session: Session, if_match: IfMatch = None,
) -> ResultatRevalidation:
    """Enregistre les valeurs corrigées et les revalide immédiatement.
    Le document reste A_VERIFIER tant qu'il n'est pas explicitement validé."""
    doc = await charger(session, ctx, document_id, verrou=True)
    verifier_version(doc, if_match)
    if doc.statut not in STATUTS_EDITABLES:
        raise erreur(409, "STATUT_INCOMPATIBLE", f"Document au statut {doc.statut.value}",
                     statut=doc.statut.value)
    resultat = await service.revalider(session, doc, corps.valeurs, ctx)
    doc.correction = corps.valeurs
    doc.anomalies = resultat.anomalies
    doc.statut = StatutDocument.A_VERIFIER
    service.appliquer_denormalisation(doc, corps.valeurs)
    await commit(session)
    avec_etag(response, doc)
    return ResultatRevalidation(statut=doc.statut, anomalies=resultat.anomalies,
                                ecart_ttc=resultat.ecart_ttc, version=doc.version)


@routeur.post("/documents/{document_id}/valider", response_model=DocumentDetail,
              responses={**REPONSES_ERREUR, 422: {"model": Erreur}})
async def valider(
    document_id: uuid.UUID, corps: Validation, request: Request, response: Response,
    ctx: Contexte, session: Session, stockage: StockageDep, envoi: EnvoiDep, settings: SettingsDep,
    if_match: IfMatch = None,
) -> DocumentDetail:
    """Validation par le comptable. Anomalie bloquante -> 422, sauf `forcer`
    avec un motif (conservé pour l'audit). Les zones confirmées ou désignées
    alimentent la mémoire fournisseur (tâche asynchrone)."""
    doc = await charger(session, ctx, document_id, verrou=True)
    verifier_version(doc, if_match)
    verifier_transition(doc, StatutDocument.VALIDE)
    valeurs = doc.correction or (doc.extraction.valeurs() if doc.extraction else None)
    if valeurs is None:
        raise erreur(409, "RIEN_A_VALIDER", "Aucune donnée extraite ni saisie")
    resultat = await service.revalider(session, doc, valeurs, ctx)
    bloquantes = [a for a in resultat.anomalies if a.severite is Severite.BLOQUANTE]
    if bloquantes and not corps.forcer:
        raise erreur(422, "ANOMALIES_BLOQUANTES", "Corriger les anomalies ou forcer avec un motif",
                     anomalies=[a.model_dump(mode="json") for a in bloquantes])
    if bloquantes and not corps.motif:
        raise erreur(422, "MOTIF_REQUIS", "Un motif est obligatoire pour forcer la validation")
    doc.statut = StatutDocument.VALIDE
    doc.anomalies = resultat.anomalies
    doc.valide_par = ctx.utilisateur_id
    doc.valide_le = service.maintenant()
    doc.validation_forcee = bool(bloquantes)
    doc.motif_forcage = corps.motif if bloquantes else None
    service.appliquer_denormalisation(doc, valeurs)
    zones = service.zones_a_apprendre(doc, valeurs, dict(corps.zones))
    await commit(session)

    if zones and valeurs.fournisseur_matricule:
        payload = ApprendreCorrectionPayload(document_id=doc.id, societe_id=doc.societe_id, zones=zones)
        try:
            await envoi.envoyer(TASK_APPRENDRE_CORRECTION, payload.model_dump(mode="json"))
        except Exception:  # non bloquant : la facture est validée
            log.warning("apprentissage non envoyé", extra={"document_id": str(doc.id)}, exc_info=True)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


@routeur.post("/documents/{document_id}/rouvrir", response_model=DocumentDetail,
              responses=REPONSES_ERREUR)
async def rouvrir(
    document_id: uuid.UUID, request: Request, response: Response, ctx: Contexte, session: Session,
    stockage: StockageDep, settings: SettingsDep, if_match: IfMatch = None,
) -> DocumentDetail:
    """Repasse une facture validée en A_VERIFIER (avant export comptable)."""
    doc = await charger(session, ctx, document_id, verrou=True)
    verifier_version(doc, if_match)
    verifier_transition(doc, StatutDocument.A_VERIFIER)
    doc.statut = StatutDocument.A_VERIFIER
    doc.valide_le = doc.valide_par = None
    doc.validation_forcee, doc.motif_forcage = False, None
    await commit(session)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


@routeur.post("/documents/{document_id}/relancer", status_code=202, response_model=DocumentDetail,
              responses=REPONSES_ERREUR)
async def relancer(
    document_id: uuid.UUID, request: Request, response: Response, ctx: Contexte, session: Session,
    stockage: StockageDep, envoi: EnvoiDep, settings: SettingsDep, if_match: IfMatch = None,
    corps: Annotated[LancementTraitement | None, Body()] = None,
) -> DocumentDetail:
    """Relance l'OCR (après une erreur, ou pour essayer le repli LLM).
    La correction en cours est abandonnée."""
    doc = await charger(session, ctx, document_id, verrou=True)
    verifier_version(doc, if_match)
    verifier_transition(doc, StatutDocument.EN_FILE)
    doc.correction = None
    doc.validation_forcee, doc.motif_forcage = False, None
    await _mettre_en_file(session, doc)
    await _lancer(envoi, doc, ctx, (corps or LancementTraitement()).use_llm)
    avec_etag(response, doc)
    return detail(request, doc, stockage, settings)


@routeur.delete("/documents/{document_id}", status_code=204, response_class=Response,
                responses=REPONSES_ERREUR)
async def supprimer(
    document_id: uuid.UUID, ctx: Contexte, session: Session, stockage: StockageDep,
    if_match: IfMatch = None,
) -> Response:
    """Supprime un document non validé (doublon, mauvais fichier). Une facture
    VALIDE est une pièce comptable : conservation légale, suppression refusée."""
    doc = await charger(session, ctx, document_id, verrou=True)
    verifier_version(doc, if_match)
    if doc.statut is StatutDocument.VALIDE:
        raise erreur(409, "CONSERVATION_LEGALE", "Pièce comptable validée : suppression interdite")
    if doc.statut is StatutDocument.EN_COURS:
        raise erreur(409, "TRAITEMENT_EN_COURS", "Traitement en cours, réessayez dans un instant")
    prefixe = document_prefix(doc.societe_id, doc.id)
    await session.delete(doc)
    await commit(session)
    try:
        await to_thread.run_sync(stockage.delete_prefix, prefixe)
    except Exception:  # la ligne est supprimée : fichiers orphelins à purger plus tard
        log.warning("fichiers non supprimés", extra={"prefixe": prefixe}, exc_info=True)
    return Response(status_code=204)
