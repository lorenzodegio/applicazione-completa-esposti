"""Genera i lotti SINTETICI per l'importazione in blocco (docs/collaudo/lotti/).

Si lancia con scripts/genera-lotto-sintetico.sh (container usa e getta con reportlab e python-docx).
Tutto è inventato: comuni (Borgoverde, Castelrovo, Pievalta), persone, indirizzi, protocolli; gli indirizzi
email usano domini di esempio (example.com / example.org).

Uscita:
- `lotti/lotto1/` — 52 documenti (PDF digitali, qualche .docx e .rtf) che formano 20 pratiche, più file da
  saltare (.jpg, .txt, .eml) e un doppione identico in `copie/`;
- `lotti/lotto2/` — 5 documenti che completano pratiche del primo lotto (o ne aprono una nuova), più una copia
  identica di un documento del primo lotto («già presente») e un file da saltare;
- `lotti/finto_motore.json` — **convenzione del finto motore**: indice per impronta sha256 di ogni documento con
  gli stessi dati stampati nel testo (tipo, data, comune, luogo, protocolli proprio/richiamati con la frase,
  tema). Il finto motore non legge i contenuti: con MOTORE_FINTO_INDICE che punta a questo file, per un
  documento il cui sha256 è nell'indice risponde con questi dati (backend/motore/finto/app.py). Il motore
  vero legge invece il testo dei PDF, che contiene davvero timbri e richiami di protocollo;
- `lotti/atteso.json` — cosa ci si aspetta dopo il primo e dopo il secondo lotto (conteggi e gruppi).

I file si rigenerano identici (PDF con `invariant`, .docx con date fisse nello zip).
"""
import datetime as dt
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

QUI = Path(__file__).resolve().parent
LOTTI = QUI / "lotti"

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]
UFFICIO_VET = "ATS Insubria - Dipartimento Veterinario e Sicurezza degli Alimenti di Origine Animale"
UFFICIO_IGP = "ATS Insubria - Dipartimento di Igiene e Prevenzione Sanitaria"

# --- gruppi (pratiche attese) ------------------------------------------------------------------------------
# Ogni documento: (lotto, tipo, formato, data, proprio, [richiamati], scrivi_anno_proprio)
#   proprio / richiamato: (numero int, anno, data del protocollo o None); anno None = non scritto nel testo
#   (il finto risponde con anno dedotto dalla data del documento, come farebbe il motore vero)
G = {
    "g01": dict(comune="Borgoverde", luogo="via delle Robinie 12", tema="Cani", segnalante="Anna Esempio",
                fatto="cinque cani tenuti in un recinto senza riparo; uno zoppica", docs=[
        (1, "esposto", "pdf", "2024-02-05", (1101, 2024, "2024-02-05"), []),
        (1, "integrazione", "pdf", "2024-02-19", (1288, 2024, "2024-02-19"), [(1101, 2024, "2024-02-05")]),
        (1, "verbale_sopralluogo", "pdf", "2024-03-04", (1460, 2024, "2024-03-04"), [(1101, 2024, "2024-02-05")]),
        (1, "riscontro_ats", "pdf", "2024-03-18", (1622, 2024, "2024-03-18"), [(1101, 2024, "2024-02-05")])]),
    "g02": dict(comune="Castelrovo", luogo="via dei Gelsi 3", tema="Animali da reddito", segnalante="Bruno Prova",
                fatto="circa 40 galline e 6 oche tenute a ridosso del confine, con escrementi accumulati", docs=[
        (1, "esposto", "pdf", "2024-04-11", (5120, 2024, "2024-04-11"), []),
        (1, "esposto", "docx", "2024-04-11", (5120, 2024, "2024-04-11"), []),           # copia Word: stesso proprio
        (1, "verbale_sopralluogo", "pdf", "2024-04-29", (5342, 2024, "2024-04-29"), [(5120, 2024, "2024-04-11")]),
        (1, "riscontro_ats", "pdf", "2024-05-13", (5601, 2024, "2024-05-13"), [(5120, 2024, "2024-04-11")])]),
    "g03": dict(comune="Pievalta", luogo="via del Castagno 21", tema="Gatti e colonie feline", segnalante="Carla Finta",
                fatto="una colonia di circa quindici gatti in un cortile condominiale, alcuni malati", docs=[
        (1, "esposto", "pdf", "2023-05-08", (3301, 2023, "2023-05-08"), []),
        (1, "inoltro_per_competenza", "pdf", "2023-05-10", (3355, 2023, "2023-05-10"), [(3301, 2023, "2023-05-08")]),
        (1, "integrazione", "pdf", "2023-05-22", (3502, 2023, "2023-05-22"), [(3301, 2023, "2023-05-08")]),
        (1, "integrazione", "pdf", "2023-06-01", (3610, 2023, "2023-06-01"), [(3301, 2023, "2023-05-08")]),
        (1, "verbale_sopralluogo", "pdf", "2023-06-12", (3777, 2023, "2023-06-12"), [(3301, 2023, "2023-05-08")]),
        (1, "riscontro_ats", "pdf", "2023-06-26", (3901, 2023, "2023-06-26"), [(3301, 2023, "2023-05-08")])]),
    "g04": dict(comune="Borgoverde", luogo="strada vicinale dei Pioppi", tema="Avvelenamenti", segnalante="Dario Inventato",
                fatto="esche sospette lungo la strada e due cani morti nell'ultima settimana", docs=[
        (1, "esposto", "pdf", "2025-01-14", (412, 2025, "2025-01-14"), []),
        (1, "lettera_avvocato", "pdf", "2025-01-28", (690, 2025, "2025-01-28"), [(412, 2025, "2025-01-14")]),
        (1, "verbale_sopralluogo", "pdf", "2025-02-03", (811, 2025, "2025-02-03"), [(412, 2025, "2025-01-14")]),
        (1, "riscontro_ats", "pdf", "2025-02-17", (1033, 2025, "2025-02-17"), [(412, 2025, "2025-01-14")])]),
    "g05": dict(comune="Castelrovo", luogo="via della Fornace 7", tema="Cani", segnalante="Elena Campione",
                fatto="un cane alla catena giorno e notte, senza cuccia e senza acqua", docs=[
        (1, "esposto", "rtf", "2023-10-02", (7012, 2023, "2023-10-02"), []),
        (2, "verbale_sopralluogo", "pdf", "2023-10-20", (7390, 2023, "2023-10-20"), [(7012, 2023, "2023-10-02")]),
        (2, "riscontro_ats", "pdf", "2023-11-06", (7655, 2023, "2023-11-06"), [(7012, 2023, "2023-10-02")])]),
    "g06": dict(comune="Pievalta", luogo="via San Rocco 40", tema="Cani", segnalante="Franco Modello",
                fatto="cani lasciati liberi che inseguono i passanti", docs=[
        (2, "esposto", "pdf", "2024-08-02", (6120, 2024, "2024-08-02"), []),
        (1, "verbale_sopralluogo", "pdf", "2024-08-26", (6475, 2024, "2024-08-26"), [(6120, 2024, "2024-08-02")]),
        (1, "riscontro_ats", "pdf", "2024-09-09", (6690, 2024, "2024-09-09"),
         [(6120, 2024, "2024-08-02"), (6475, 2024, "2024-08-26")])]),
    "g07": dict(comune="Borgoverde", luogo="vicolo del Forno 2", tema="Gatti e colonie feline", segnalante="Giulia Esempio",
                fatto="gatti chiusi in un garage, odori molesti", docs=[
        (1, "esposto", "pdf", "2024-06-03", (2207, 2024, "2024-06-03"), []),
        # il riscontro cita «prot. n. 2207» senza anno: anno dedotto dalla sua data
        (1, "riscontro_ats", "pdf", "2024-07-15", (2950, 2024, "2024-07-15"), [(2207, None, None)])]),
    "g08": dict(comune="Castelrovo", luogo="cascina Molinetto", tema="Animali da reddito", segnalante="Ivo Prova",
                fatto="liquami dell'allevamento sversati nel fosso", docs=[
        # il timbro dell'esposto non riporta l'anno: anno dedotto dalla data del documento
        (1, "esposto", "pdf", "2023-09-11", (2410, None, None), []),
        (1, "integrazione", "pdf", "2023-09-25", (2533, 2023, "2023-09-25"), [(2410, 2023, None)]),
        (1, "riscontro_ats", "pdf", "2023-10-16", (2790, 2023, "2023-10-16"), [(2410, 2023, None)])]),
    "g09": dict(comune="Pievalta", luogo="via del Mulino Vecchio 8", tema="Cani", segnalante="Luca Finto",
                fatto="un cane che abbaia tutta la notte in un cortile", docs=[
        (1, "esposto", "pdf", "2024-03-01", (1777, 2024, "2024-03-01"), []),
        (1, "verbale_sopralluogo", "pdf", "2024-03-20", (1990, 2024, "2024-03-20"), [(1777, 2024, "2024-03-01")])]),
    # stesso indirizzo di g09, tre mesi dopo, nessun protocollo in comune: PROPOSTA «stesso luogo»
    "g10": dict(comune="Pievalta", luogo="via del Mulino Vecchio 8", tema="Cani", segnalante="Marta Modello",
                fatto="lo stesso cane del cortile, ora libero sulla strada", docs=[
        (1, "esposto", "pdf", "2024-06-20", (4081, 2024, "2024-06-20"), []),
        (1, "riscontro_ats", "pdf", "2024-07-15", (4310, 2024, "2024-07-15"), [(4081, 2024, "2024-06-20")])]),
    "g11": dict(comune="Borgoverde", luogo="via dei Tigli 5", tema="Gatti e colonie feline", segnalante="Nadia Prova",
                fatto="gatti abbandonati in un appartamento sfitto", docs=[
        (1, "esposto", "rtf", "2025-03-03", (1504, 2025, "2025-03-03"), []),
        (1, "riscontro_ats", "docx", "2025-04-07", (1888, 2025, "2025-04-07"), [(1504, 2025, "2025-03-03")])]),
    # stesso numero di g13, anno diverso: NON si uniscono
    "g12": dict(comune="Castelrovo", luogo="piazza del Mercato 1", tema="Animali da reddito", segnalante="Oscar Esempio",
                fatto="maiali tenuti in un box troppo piccolo", docs=[
        (1, "esposto", "pdf", "2025-01-08", (45, 2025, "2025-01-08"), []),
        (1, "riscontro_ats", "pdf", "2025-02-10", (377, 2025, "2025-02-10"), [(45, 2025, "2025-01-08")])]),
    "g13": dict(comune="Pievalta", luogo="via Fontana 14", tema="Cani", segnalante="Paola Inventata",
                fatto="un cane magro e ferito in un giardino", docs=[
        (1, "esposto", "pdf", "2024-01-09", (45, 2024, "2024-01-09"), []),
        (1, "riscontro_ats", "pdf", "2024-02-12", (402, 2024, "2024-02-12"), [(45, 2024, "2024-01-09")])]),
    # anno mancante ma date a più di 18 mesi: NON si uniscono (due pratiche)
    "g14": dict(comune="Pievalta", luogo="località Prato Lungo", tema="Avvelenamenti", segnalante="Quirino Prova",
                fatto="bocconi avvelenati trovati nel parco", docs=[
        (1, "esposto", "pdf", "2023-01-16", (1580, 2023, "2023-01-16"), [])]),
    "g14b": dict(comune="Pievalta", luogo="località Prato Lungo", tema="Avvelenamenti", segnalante="Quirino Prova",
                 fatto="bocconi avvelenati trovati nel parco", docs=[
        (1, "riscontro_ats", "pdf", "2025-03-10", (2111, 2025, "2025-03-10"), [(1580, None, None)])]),
    "g15": dict(comune="Borgoverde", luogo="via del Lavatoio 9", tema="Cani", segnalante="Rita Esempio",
                fatto="otto cani in un canile abusivo", docs=[
        (1, "esposto", "pdf", "2025-04-02", (2600, 2025, "2025-04-02"), []),
        (1, "verbale_sopralluogo", "pdf", "2025-04-16", (2799, 2025, "2025-04-16"), [(2600, 2025, "2025-04-02")]),
        (1, "verbale_sopralluogo", "pdf", "2025-05-14", (3150, 2025, "2025-05-14"), [(2600, 2025, "2025-04-02")]),
        (1, "riscontro_ats", "pdf", "2025-05-28", (3322, 2025, "2025-05-28"), [(2600, 2025, "2025-04-02")])]),
    "g16": dict(comune="Castelrovo", luogo="via Garibaldi 30", tema="Gatti e colonie feline", segnalante="Sergio Finto",
                fatto="colonia felina alimentata in modo disordinato, rifiuti nel cortile", docs=[
        (1, "esposto", "pdf", "2025-02-03", (900, 2025, "2025-02-03"), []),
        (1, "integrazione", "docx", "2025-02-17", (1011, 2025, "2025-02-17"), [(900, 2025, "2025-02-03")]),
        (1, "riscontro_ats", "pdf", "2025-03-17", (1350, 2025, "2025-03-17"), [(900, 2025, "2025-02-03")])]),
    # stesso indirizzo di g16 ma dieci mesi dopo: nessuna proposta
    "g17": dict(comune="Castelrovo", luogo="via Garibaldi 30", tema="Gatti e colonie feline", segnalante="Teresa Prova",
                fatto="di nuovo gatti e rifiuti nel cortile", docs=[
        (1, "esposto", "pdf", "2025-12-01", (9120, 2025, "2025-12-01"), []),
        (2, "riscontro_ats", "pdf", "2026-01-12", (220, 2026, "2026-01-12"), [(9120, 2025, "2025-12-01")])]),
    "g18": dict(comune="Pievalta", luogo="via dei Mulini 3", tema="Animali da reddito", segnalante="Ugo Esempio",
                fatto="cavalli lasciati senza acqua in un recinto", docs=[
        (1, "esposto", "pdf", "2025-06-09", (4700, 2025, "2025-06-09"), []),
        (1, "verbale_sopralluogo", "pdf", "2025-06-23", (4855, 2025, "2025-06-23"), [(4700, 2025, "2025-06-09")]),
        (1, "riscontro_ats", "pdf", "2025-07-07", (5010, 2025, "2025-07-07"), [(4700, 2025, "2025-06-09")])]),
    "g19": dict(comune="Borgoverde", luogo="cascina Bassa", tema="Animali da reddito", segnalante="Vera Modello",
                fatto="bovini in una stalla con il tetto crollato", docs=[
        (1, "esposto", "pdf", "2023-03-06", (1212, 2023, "2023-03-06"), []),
        (1, "verbale_sopralluogo", "pdf", "2023-03-20", (1440, 2023, "2023-03-20"), [(1212, 2023, "2023-03-06")]),
        (1, "riscontro_ats", "pdf", "2023-04-03", (1601, 2023, "2023-04-03"), [(1212, 2023, "2023-03-06")])]),
    # solo nel secondo lotto: una pratica nuova (esposto senza riscontro)
    "g21": dict(comune="Castelrovo", luogo="via del Pozzo 11", tema="Cani", segnalante="Walter Prova",
                fatto="un cane chiuso su un balcone al sole", docs=[
        (2, "esposto", "pdf", "2026-02-02", (1330, 2026, "2026-02-02"), [])]),
}

TITOLI = {"esposto": "Esposto", "integrazione": "Integrazione all'esposto", "verbale_sopralluogo": "Verbale di sopralluogo",
          "riscontro_ats": "Riscontro", "inoltro_per_competenza": "Inoltro per competenza",
          "lettera_avvocato": "Diffida"}


def numero(n: int) -> str:
    return f"{n:07d}"


def data_it(iso: str) -> str:
    return dt.date.fromisoformat(iso).strftime("%d/%m/%Y")


def data_lunga(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {MESI[d.month - 1]} {d.year}"


def frase_proprio(p) -> str:
    n, anno, giorno = p
    return f"Prot. n. {numero(n)}/{anno} del {data_it(giorno)}" if anno else f"Prot. n. {numero(n)}"


def frase_richiamo(tipo: str, r) -> str:
    n, anno, giorno = r
    testo = f"{numero(n)}/{anno}" if anno else str(n)
    quando = f" del {data_it(giorno)}" if giorno else ""
    return {"integrazione": f"Ad integrazione del mio esposto prot. n. {testo}{quando}",
            "verbale_sopralluogo": f"a seguito della segnalazione prot. n. {testo}{quando}",
            "inoltro_per_competenza": f"si inoltra per competenza la segnalazione prot. n. {testo}{quando}",
            "lettera_avvocato": f"con riferimento all'esposto prot. n. {testo}{quando}"}.get(
        tipo, f"Rif. prot. n. {testo}{quando}")


def righe_documento(g: dict, doc) -> tuple[list[str], dict]:
    """Testo stampato e dati per l'indice del finto motore (gli stessi)."""
    _, tipo, _, giorno, proprio, richiamati = doc
    luogo_completo = f"{g['luogo']}, {g['comune']}"
    frase_data = f"{g['comune']}, {data_lunga(giorno)}"
    frase_luogo = f"in {luogo_completo}"
    timbro = frase_proprio(proprio)
    richiami = [frase_richiamo(tipo, r) for r in richiamati]
    if tipo in ("esposto", "integrazione"):
        righe = [f"ATS Insubria - timbro di arrivo: {timbro}", "", "Spett.le ATS Insubria",
                 "Dipartimento Veterinario", "", f"Oggetto: {TITOLI[tipo].lower()} - {g['fatto'][:60]}", ""]
        righe += [f"{x}," for x in richiami]
        righe += [f"Io sottoscritto/a {g['segnalante']}, residente a {g['comune']}, segnalo che {frase_luogo}",
                  f"si trovano {g['fatto']}.", "La situazione si ripete da settimane. Chiedo un sopralluogo.",
                  "Recapito: segnalante@example.com", "", frase_data, g["segnalante"]]
    elif tipo == "verbale_sopralluogo":
        righe = [UFFICIO_VET, timbro, "", "VERBALE DI SOPRALLUOGO", "",
                 f"In data {data_it(giorno)}, {richiami[0] if richiami else 'su iniziativa del servizio'},",
                 f"il veterinario ufficiale e la Polizia Locale si sono recati {frase_luogo}.",
                 f"Si constata: {g['fatto']}.", "Si impartiscono prescrizioni al detentore.", "", frase_data,
                 "Il veterinario ufficiale (firma di prova)"]
    elif tipo == "inoltro_per_competenza":
        righe = [f"Polizia Locale di {g['comune']}", timbro, "", "Spett.le ATS Insubria",
                 f"Oggetto: {TITOLI[tipo].lower()}", "", f"Con la presente {richiami[0]},",
                 f"relativa a fatti accaduti {frase_luogo}:", f"{g['fatto']}.", "", frase_data,
                 "Il Comandante (firma di prova)"]
    elif tipo == "lettera_avvocato":
        righe = ["Studio Legale Esempio - avvocato@example.org", timbro, "", "Spett.le ATS Insubria", "",
                 f"Oggetto: diffida - {richiami[0]}", "",
                 f"In nome e per conto del mio assistito, per i fatti accaduti {frase_luogo}",
                 f"({g['fatto']}),",
                 "si chiede di conoscere l'esito degli accertamenti.", "", frase_data, "Avv. Mario Esempio (firma di prova)"]
    else:  # riscontro_ats
        righe = [UFFICIO_VET, timbro] + [f"{x}" for x in richiami] + [
            "", f"Gentile {g['segnalante']},", f"in riferimento alla sua segnalazione sui fatti {frase_luogo}",
            f"({g['fatto']}),",
            "le comunichiamo che il sopralluogo si è svolto e che al detentore sono state impartite prescrizioni.",
            "La pratica è conclusa.", "", frase_data, "Il Direttore del Servizio (firma di prova)"]
    n, anno, data_prot = proprio
    protocolli = [{"numero": numero(n), "anno": anno or dt.date.fromisoformat(giorno).year, "anno_dedotto": anno is None,
                   "data": data_prot, "ruolo": "proprio", "frase": timbro}]
    for r, frase in zip(richiamati, richiami):
        rn, ranno, rdata = r
        protocolli.append({"numero": numero(rn), "anno": ranno or dt.date.fromisoformat(giorno).year,
                           "anno_dedotto": ranno is None, "data": rdata, "ruolo": "richiamato", "frase": frase})
    dati = {"tipo": tipo, "data": giorno, "comune": g["comune"], "luogo": luogo_completo, "frase_luogo": frase_luogo,
            "frase_data": frase_data, "tema": g["tema"], "frase_tema": g["fatto"][:120], "protocolli": protocolli}
    return righe, dati


def scrivi_pdf(percorso: Path, righe: list[str]) -> None:
    c = canvas.Canvas(str(percorso), pagesize=A4, invariant=1)
    c.setTitle("Documento sintetico")
    y = A4[1] - 60
    c.setFont("Helvetica", 10.5)
    for r in righe:
        c.drawString(56, y, r)
        y -= 16
    c.showPage()
    c.save()


def scrivi_docx(percorso: Path, righe: list[str]) -> None:
    d = Document()
    for r in righe:
        d.add_paragraph(r)
    grezzo = io.BytesIO()
    d.save(grezzo)
    # zip con date fisse: lo stesso documento si rigenera identico
    with zipfile.ZipFile(io.BytesIO(grezzo.getvalue())) as src, zipfile.ZipFile(percorso, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            nuovo = zipfile.ZipInfo(info.filename, date_time=(2024, 1, 1, 0, 0, 0))
            nuovo.compress_type = zipfile.ZIP_DEFLATED
            dst.writestr(nuovo, src.read(info.filename))


def scrivi_rtf(percorso: Path, righe: list[str]) -> None:
    def esc(t: str) -> str:
        out = t.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
        return "".join(c if ord(c) < 128 else f"\\u{ord(c)}?" for c in out)
    corpo = "\\par\n".join(esc(r) for r in righe)
    percorso.write_text("{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Helvetica;}}\\f0\\fs22\n" + corpo + "\\par\n}\n",
                        encoding="ascii")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    if LOTTI.exists():
        shutil.rmtree(LOTTI)
    cartelle = {1: LOTTI / "lotto1", 2: LOTTI / "lotto2"}
    for c in cartelle.values():
        c.mkdir(parents=True)
    indice: dict[str, dict] = {}
    file_per: dict[str, Path] = {}
    documenti = {1: 0, 2: 0}
    for nome_g, g in G.items():
        for i, doc in enumerate(g["docs"], 1):
            lotto, tipo, formato = doc[0], doc[1], doc[2]
            righe, dati = righe_documento(g, doc)
            p = cartelle[lotto] / f"{nome_g}_{i}_{tipo}.{formato}"
            {"pdf": scrivi_pdf, "docx": scrivi_docx, "rtf": scrivi_rtf}[formato](p, righe)
            indice[sha(p)] = dati
            file_per[f"{nome_g}_{i}"] = p
            documenti[lotto] += 1
    # formati da saltare, doppioni
    (cartelle[1] / "foto_cortile_1.jpg").write_bytes(b"\xff\xd8\xff\xe0 immagine sintetica 1 \xff\xd9")
    (cartelle[1] / "foto_cortile_2.jpg").write_bytes(b"\xff\xd8\xff\xe0 immagine sintetica 2 \xff\xd9")
    (cartelle[1] / "appunti.txt").write_text("Appunti sintetici: nessun dato reale.\n", encoding="utf-8")
    (cartelle[1] / "messaggio.eml").write_text("From: prova@example.com\nSubject: prova\n\nTesto sintetico.\n",
                                                encoding="utf-8")
    (cartelle[1] / "copie").mkdir()
    shutil.copyfile(file_per["g01_1"], cartelle[1] / "copie" / "g01_1_esposto_copia.pdf")   # doppione nel lotto
    shutil.copyfile(file_per["g04_1"], cartelle[2] / "g04_1_esposto_rinviato.pdf")           # già presente
    (cartelle[2] / "elenco.txt").write_text("Elenco sintetico dei file del secondo lotto.\n", encoding="utf-8")

    (LOTTI / "finto_motore.json").write_text(json.dumps(
        {"descrizione": "Indice per impronta sha256 del finto motore (dati sintetici): vedi docs/collaudo/genera_lotti.py",
         "documenti": dict(sorted(indice.items()))}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    gruppi_1 = sorted(n for n, g in G.items() if any(d[0] == 1 for d in g["docs"]))
    atteso = {
        "lotto1": {"documenti": documenti[1], "pratiche": len(gruppi_1), "doppioni_nel_lotto": 1,
                   "saltati_per_formato": {".eml": 1, ".jpg": 2, ".txt": 1}, "gia_presenti": 0,
                   "proposte_stesso_luogo_tra_pratiche": 1,
                   "documenti_per_gruppo": {n: sum(1 for d in G[n]["docs"] if d[0] == 1) for n in gruppi_1}},
        "lotto2": {"documenti": documenti[2], "gia_presenti": 1, "saltati_per_formato": {".txt": 1},
                   "pratiche_dopo": len(G), "documenti_per_gruppo_dopo": {n: len(g["docs"]) for n, g in G.items()}},
        "note": "g12/g13: stesso numero, anni diversi (separate); g14/g14b: anno dedotto a più di 18 mesi (separate); "
                "g09/g10: proposta «stesso luogo» (separate finché una persona non conferma); g16/g17: stesso luogo "
                "a dieci mesi (nessuna proposta); g06: l'esposto arriva col secondo lotto e la pratica dell'esposto "
                "assorbe quella del primo lotto (svuotata).",
    }
    (LOTTI / "atteso.json").write_text(json.dumps(atteso, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Lotto 1: {documenti[1]} documenti, {len(gruppi_1)} pratiche attese; lotto 2: {documenti[2]} documenti; "
          f"pratiche dopo il lotto 2: {len(G)}")


if __name__ == "__main__":
    main()
