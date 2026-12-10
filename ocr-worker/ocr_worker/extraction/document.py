"""Index des blocs OCR d'un document et recherche spatiale libellé -> valeur.

Une valeur se trouve, par ordre de fiabilité :

1. dans le même bloc que son libellé (« Total TTC : 1 190,780 ») ;
2. à droite sur la même ligne (tableau de totaux en deux colonnes) ;
   à GAUCHE si le libellé est en arabe (lecture de droite à gauche) ;
3. juste en dessous (en-tête de colonne, libellé au-dessus du montant).

Le score de position est multiplié par la confiance OCR du bloc de la valeur.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from ocr_contracts.enums import Ecriture
from ocr_contracts.schemas import BBox, BlocOCR, ResultatOCRBrut

from ocr_worker.extraction.lexique import LIBELLES_MONTANT, libelles_presents
from ocr_worker.extraction.normalize import normaliser_texte

T = TypeVar("T")

SCORE_MEME_BLOC = 0.96
SCORE_DROITE = 0.93
SCORE_DESSOUS = 0.78
DECOTE_RANG = 0.08  # 2e valeur à droite : 0.82, etc.


@dataclass(slots=True)
class Bloc:
    index: int
    page: int
    ligne: int
    texte: str
    norm: str
    confiance: float
    bbox: BBox
    ecriture: Ecriture
    libelles: list[str] = field(default_factory=list)
    # Position (dans `norm`) de la fin du libellé le plus à droite : le reste
    # du bloc peut contenir la valeur (« Total TTC 1 190,780 »).
    fin_libelle_norm: int = 0

    @property
    def est_libelle_montant(self) -> bool:
        return any(c in LIBELLES_MONTANT for c in self.libelles)


@dataclass(frozen=True, slots=True)
class Candidat(Generic[T]):
    valeur: T
    score: float
    bbox: BBox | None
    texte_brut: str | None
    origine: str  # « meme_bloc », « droite », « dessous », « modele », « tva », …


class DocumentIndex:
    def __init__(self, resultat: ResultatOCRBrut) -> None:
        self.blocs: list[Bloc] = []
        self.ratio_page: dict[int, float] = {}  # hauteur / largeur
        for page in resultat.pages:
            self.ratio_page[page.numero] = page.hauteur_px / max(page.largeur_px, 1)
            for b in page.blocs:
                self.blocs.append(self._bloc(len(self.blocs), page.numero, b))

    @staticmethod
    def _bloc(index: int, page: int, b: BlocOCR) -> Bloc:
        norm = normaliser_texte(b.texte)
        trouves = libelles_presents(norm)
        return Bloc(
            index=index,
            page=page,
            ligne=b.ligne if b.ligne is not None else -1,
            texte=b.texte,
            norm=norm,
            confiance=b.confiance,
            bbox=b.bbox,
            ecriture=b.ecriture,
            libelles=[cle for cle, _ in trouves],
            fin_libelle_norm=max((m.end() for _, m in trouves), default=0),
        )

    # --- accès -----------------------------------------------------------

    def pages(self) -> list[int]:
        return sorted(self.ratio_page)

    def blocs_page(self, page: int) -> list[Bloc]:
        return [b for b in self.blocs if b.page == page]

    def meme_ligne(self, bloc: Bloc) -> list[Bloc]:
        """Blocs de la même ligne, de gauche à droite."""
        return sorted(
            (b for b in self.blocs if b.page == bloc.page and b.ligne == bloc.ligne),
            key=lambda b: b.bbox.x0,
        )

    def avec_libelle(self, cle: str) -> Iterator[Bloc]:
        return (b for b in self.blocs if cle in b.libelles)

    def texte_complet(self) -> str:
        return "\n".join(b.texte for b in self.blocs)

    # --- recherche spatiale ----------------------------------------------

    def valeurs_pres_de(
        self,
        libelle: Bloc,
        lire: Callable[[str], list[tuple[T, str]]],
        dessous: bool = True,
        max_droite: int = 2,
    ) -> list[Candidat[T]]:
        """Candidats valeurs autour d'un bloc libellé.

        `lire(texte)` renvoie les valeurs trouvées dans un texte brut, avec le
        fragment lu. Pour le même bloc, on ne lit que ce qui suit le libellé.
        """
        candidats: list[Candidat[T]] = []

        # 1. même bloc, après le libellé
        reste = _reste_apres_libelle(libelle)
        for valeur, brut in lire(reste):
            candidats.append(
                Candidat(valeur, SCORE_MEME_BLOC * libelle.confiance, libelle.bbox, brut, "meme_bloc")
            )

        # 2. même ligne : à droite (latin) ou à gauche (arabe)
        ligne = self.meme_ligne(libelle)
        pos = ligne.index(libelle)
        voisins = ligne[pos + 1 :] if libelle.ecriture is Ecriture.LATIN else ligne[:pos][::-1]
        rang = 0
        for voisin in voisins:
            if voisin.libelles and voisin.est_libelle_montant and voisin is not libelle:
                # Libellé suivant : sa valeur ne nous appartient pas, sauf si le
                # bloc porte aussi un montant après le libellé (déjà le cas 1).
                break
            ecart = (
                voisin.bbox.x0 - libelle.bbox.x1
                if libelle.ecriture is Ecriture.LATIN
                else libelle.bbox.x0 - voisin.bbox.x1
            )
            if ecart > 0.6:
                break
            for valeur, brut in lire(voisin.texte):
                score = (SCORE_DROITE - DECOTE_RANG * rang) * voisin.confiance
                candidats.append(Candidat(valeur, score, voisin.bbox, brut, "droite"))
                rang += 1
            if rang >= max_droite:
                break

        # 3. dessous : chevauchement horizontal, à moins de 2,5 hauteurs
        if dessous:
            h = libelle.bbox.hauteur
            sous = sorted(
                (
                    b
                    for b in self.blocs
                    if b.page == libelle.page
                    and b.bbox.y0 >= libelle.bbox.y1 - 0.2 * h
                    and b.bbox.y0 - libelle.bbox.y1 < 2.5 * h
                    and _chevauchement_x(b.bbox, libelle.bbox) > 0.3
                ),
                key=lambda b: b.bbox.y0,
            )
            for b in sous[:1]:
                for valeur, brut in lire(b.texte):
                    candidats.append(
                        Candidat(valeur, SCORE_DESSOUS * b.confiance, b.bbox, brut, "dessous")
                    )
        return candidats


def _reste_apres_libelle(bloc: Bloc) -> str:
    """Partie du texte brut qui suit le libellé (approximation par mots :
    le texte normalisé conserve l'ordre et le nombre de mots du brut)."""
    if not bloc.fin_libelle_norm:
        return ""
    nb_mots_libelle = len(bloc.norm[: bloc.fin_libelle_norm].split())
    mots_bruts = bloc.texte.split()
    # Le brut peut coller la ponctuation (« TTC: ») : on compte les mots
    # normalisés de chaque mot brut pour rester aligné.
    vus, i = 0, 0
    while i < len(mots_bruts) and vus < nb_mots_libelle:
        vus += max(1, len(normaliser_texte(mots_bruts[i]).split()))
        i += 1
    return " ".join(mots_bruts[i:])


def _chevauchement_x(a: BBox, b: BBox) -> float:
    inter = min(a.x1, b.x1) - max(a.x0, b.x0)
    return max(0.0, inter) / max(1e-6, min(a.largeur, b.largeur))


def meilleurs(candidats: Iterable[Candidat[T]], n: int = 3) -> list[Candidat[T]]:
    """Top-n par score, une seule entrée par valeur (le meilleur score)."""
    par_valeur: dict[object, Candidat[T]] = {}
    for c in candidats:
        if c.valeur not in par_valeur or c.score > par_valeur[c.valeur].score:
            par_valeur[c.valeur] = c
    return sorted(par_valeur.values(), key=lambda c: c.score, reverse=True)[:n]
