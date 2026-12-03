"""Rendus d'une lettre : HTML (aperçu), PDF (WeasyPrint) et Word (python-docx)."""
from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import LOGO_PATH
from .texte import blocs, multiligne_html, vers_html

_WEB = Path(__file__).resolve().parent / "web"
_env = Environment(loader=FileSystemLoader(_WEB), autoescape=select_autoescape(["html"]))

POLICE_CORPS = "Times New Roman"
POLICE_TITRES = "Arial"


def _logo_data_uri() -> str:
    if LOGO_PATH.exists():
        return "data:image/png;base64," + base64.b64encode(LOGO_PATH.read_bytes()).decode()
    return ""


def html_lettre(
    lettre: dict[str, Any], parametres: dict[str, Any], reference: str, apercu: bool = False
) -> str:
    lettre = dict(lettre)
    lettre["corps_html"] = vers_html(lettre.get("corps_typo") or lettre["corps"])
    lettre["destinataire_html"] = multiligne_html(lettre["destinataire"])
    return _env.get_template("lettre_doc.html").render(
        lettre=lettre, p=parametres, reference=reference, logo=_logo_data_uri(), apercu=apercu
    )


def pdf_lettre(lettre: dict[str, Any], parametres: dict[str, Any], reference: str) -> bytes:
    from weasyprint import HTML  # import tardif : chargement lourd

    return HTML(string=html_lettre(lettre, parametres, reference)).write_pdf()


# ---------------------------------------------------------------------- DOCX

def _rgb(hexa: str) -> RGBColor:
    h = (hexa or "#1F3A68").lstrip("#")
    try:
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except (ValueError, IndexError):
        return RGBColor(0x1F, 0x3A, 0x68)


def _bordure_bas(paragraphe, couleur: str, epaisseur: int = 12) -> None:
    pPr = paragraphe._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    bas = OxmlElement("w:bottom")
    bas.set(qn("w:val"), "single")
    bas.set(qn("w:sz"), str(epaisseur))
    bas.set(qn("w:space"), "4")
    bas.set(qn("w:color"), (couleur or "#1F3A68").lstrip("#"))
    bdr.append(bas)
    pPr.append(bdr)


def _bordure_haut(paragraphe, couleur: str = "BBBBBB") -> None:
    pPr = paragraphe._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    haut = OxmlElement("w:top")
    haut.set(qn("w:val"), "single")
    haut.set(qn("w:sz"), "4")
    haut.set(qn("w:space"), "4")
    haut.set(qn("w:color"), couleur)
    bdr.append(haut)
    pPr.append(bdr)


def _espacement(p, avant: float = 0, apres: float = 0, interligne: float | None = None) -> None:
    pf = p.paragraph_format
    pf.space_before = Pt(avant)
    pf.space_after = Pt(apres)
    if interligne:
        pf.line_spacing = interligne


def _ajouter_runs(p, segments, taille: float | None = None) -> None:
    for txt, gras, ital in segments:
        r = p.add_run(txt)
        r.bold = gras or None
        r.italic = ital or None
        if taille:
            r.font.size = Pt(taille)


def _largeurs(table, largeurs) -> None:
    """Fixe les largeurs de colonnes (Word lit les cellules, LibreOffice la grille)."""
    table.autofit = False
    tblPr = table._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)
    for col, largeur in zip(table.columns, largeurs):
        col.width = largeur
        for cellule in col.cells:
            cellule.width = largeur
    for gc, largeur in zip(table._tbl.tblGrid.findall(qn("w:gridCol")), largeurs):
        gc.set(qn("w:w"), str(int(largeur.twips if hasattr(largeur, "twips") else largeur / 635)))


def docx_lettre(lettre: dict[str, Any], parametres: dict[str, Any], reference: str) -> bytes:
    couleur = parametres.get("couleur") or "#1F3A68"
    doc = Document()

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = POLICE_CORPS
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), POLICE_CORPS)

    section = doc.sections[0]
    section.page_height, section.page_width = Cm(29.7), Cm(21.0)
    section.top_margin, section.bottom_margin = Cm(1.6), Cm(2.0)
    section.left_margin, section.right_margin = Cm(2.2), Cm(2.0)
    section.footer_distance = Cm(0.9)
    largeur_utile = Cm(21.0 - 2.2 - 2.0)

    # ---- pied de page
    pied = section.footer.paragraphs[0]
    pied.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _bordure_haut(pied)
    contacts = [
        c for c in [
            parametres.get("telephone") and f"Tél. {parametres['telephone']}",
            parametres.get("email"), parametres.get("site"),
        ] if c
    ]
    ligne1 = parametres.get("institution_nom", "")
    if parametres.get("adresse"):
        ligne1 += f" — {parametres['adresse']}"
    r = pied.add_run(ligne1)
    r.font.size, r.font.name = Pt(8), POLICE_TITRES
    if contacts:
        r.add_break()
        r2 = pied.add_run(" · ".join(contacts))
        r2.font.size, r2.font.name = Pt(8), POLICE_TITRES

    # ---- en-tête : logo + nom de l'établissement
    t = doc.add_table(rows=1, cols=2)
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    _largeurs(t, [Cm(3.0), Cm(21.0 - 2.2 - 2.0 - 3.0)])
    c_logo, c_txt = t.rows[0].cells
    p_logo = c_logo.paragraphs[0]
    if LOGO_PATH.exists():
        p_logo.add_run().add_picture(str(LOGO_PATH), height=Cm(2.3))
    else:
        rs = p_logo.add_run(parametres.get("institution_sigle", ""))
        rs.bold, rs.font.size, rs.font.color.rgb = True, Pt(16), _rgb(couleur)
        rs.font.name = POLICE_TITRES
    p_nom = c_txt.paragraphs[0]
    _espacement(p_nom, avant=10)
    rn = p_nom.add_run(parametres.get("institution_nom", "").upper())
    rn.bold, rn.font.size, rn.font.color.rgb, rn.font.name = True, Pt(13), _rgb(couleur), POLICE_TITRES
    if parametres.get("institution_devise"):
        pd = c_txt.add_paragraph()
        rd = pd.add_run(parametres["institution_devise"])
        rd.italic, rd.font.size, rd.font.name = True, Pt(9), POLICE_TITRES
        _espacement(pd)
    coord = [c for c in [
        parametres.get("adresse"),
        parametres.get("telephone") and f"Tél. {parametres['telephone']}",
        parametres.get("email"),
    ] if c]
    if coord:
        pc = c_txt.add_paragraph()
        rc = pc.add_run(" · ".join(coord))
        rc.font.size, rc.font.name = Pt(8.5), POLICE_TITRES
        _espacement(pc)
    trait = doc.add_paragraph()
    _espacement(trait, apres=6)
    _bordure_bas(trait, couleur, 12)
    trait.paragraph_format.line_spacing = Pt(2)

    # ---- référence et date
    m = doc.add_table(rows=1, cols=2)
    _largeurs(m, [Cm(8.4), Cm(8.4)])
    g, d = m.rows[0].cells
    pr = g.paragraphs[0]
    rr = pr.add_run(reference)
    rr.bold, rr.font.size = True, Pt(11)
    pdte = d.paragraphs[0]
    pdte.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    pdte.add_run(lettre["lieu_date"]).font.size = Pt(11)

    est_lettre = lettre["genre"] == "lettre"

    def bloc_destinataire(retrait: bool) -> None:
        if not lettre["destinataire"]:
            return
        lignes = [l.strip() for l in lettre["destinataire"].splitlines() if l.strip()]
        for i, l in enumerate(lignes):
            p = doc.add_paragraph()
            if retrait:
                p.paragraph_format.left_indent = Cm(8.8)
            _espacement(p, avant=24 if (i == 0 and retrait) else 0)
            from .texte import runs as _runs
            _ajouter_runs(p, _runs(l))

    def bloc_objet(avant: float) -> None:
        if not lettre["objet"]:
            return
        p = doc.add_paragraph()
        _espacement(p, avant=avant, apres=4)
        ro = p.add_run("Objet")
        ro.bold, ro.underline = True, True
        p.add_run("\u00a0: " + lettre["objet"])

    if est_lettre:
        bloc_destinataire(True)
        bloc_objet(24)
    else:
        if lettre["titre_document"]:
            pt = doc.add_paragraph()
            pt.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _espacement(pt, avant=34, apres=22)
            rt = pt.add_run(lettre["titre_document"].upper())
            rt.bold, rt.underline = True, True
            rt.font.size, rt.font.name, rt.font.color.rgb = Pt(17), POLICE_TITRES, _rgb(couleur)
        bloc_destinataire(False)
        bloc_objet(0)

    # ---- corps
    premier = True
    for b in blocs(lettre.get("corps_typo") or lettre["corps"]):
        if b["type"] == "liste":
            for i, ligne in enumerate(b["lignes"]):
                p = doc.add_paragraph(style="List Bullet")
                _espacement(p, apres=10 if i == len(b["lignes"]) - 1 else 3)
                _ajouter_runs(p, ligne)
            continue
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        _espacement(p, avant=18 if premier else 0, apres=10 if not est_lettre else 8,
                    interligne=1.5 if not est_lettre else 1.15)
        if lettre["genre"] == "attestation":
            p.paragraph_format.first_line_indent = Cm(1.0)
        for i, ligne in enumerate(b["lignes"]):
            if i:
                p.add_run().add_break()
            _ajouter_runs(p, ligne)
        premier = False

    # ---- signature
    s = lettre["signataire"]
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(8.3)
    p.paragraph_format.keep_with_next = True
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _espacement(p, avant=24, apres=0)
    p.add_run(s.get("titre", "")).bold = True
    vide = doc.add_paragraph()
    vide.paragraph_format.left_indent = Cm(8.3)
    vide.paragraph_format.keep_with_next = True
    _espacement(vide, avant=0, apres=0)
    vide.paragraph_format.line_spacing = Cm(2.4)
    pn = doc.add_paragraph()
    pn.paragraph_format.left_indent = Cm(8.3)
    pn.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _espacement(pn)
    pn.add_run(s.get("nom", "")).bold = True

    tampon = io.BytesIO()
    doc.save(tampon)
    return tampon.getvalue()
