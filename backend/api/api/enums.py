from enum import StrEnum


class Ruolo(StrEnum):
    smistatore = "smistatore"
    operatore = "operatore"
    amministratore = "amministratore"


class Provider(StrEnum):
    locale = "locale"
    microsoft = "microsoft"


class Canale(StrEnum):
    caricamento_manuale = "caricamento_manuale"
    import_cartella = "import_cartella"
    importazione_storica = "importazione_storica"   # documenti storici importati in blocco: pratiche già chiuse
<<<<<<< HEAD
    sharepoint = "sharepoint"                       # file messo direttamente su SharePoint («Lavoro» o «Da acquisire»)
=======
>>>>>>> origin/Syed


class Stato(StrEnum):
    IN_ANALISI = "IN_ANALISI"
    DA_SMISTARE = "DA_SMISTARE"
    DA_VALIDARE = "DA_VALIDARE"
    IN_LAVORAZIONE = "IN_LAVORAZIONE"
    CHIUSA = "CHIUSA"


class TipoArchivio(StrEnum):
    locale = "locale"
    sharepoint = "sharepoint"


class StatoLavoro(StrEnum):
    in_coda = "in_coda"
    in_corso = "in_corso"
    completato = "completato"
    errore = "errore"


class OrigineValutazione(StrEnum):
    applicazione = "applicazione"
    import_ats = "import_ats"


class OrigineTema(StrEnum):
    ia = "ia"
    operatore = "operatore"


class StatoTema(StrEnum):
    proposto = "proposto"
    confermato = "confermato"
    scartato = "scartato"


class StatoAttivita(StrEnum):
    prevista = "prevista"
    in_corso = "in_corso"
    conclusa = "conclusa"
    annullata = "annullata"


class StatoImportazione(StrEnum):
    in_coda = "in_coda"            # chiesta (pagina o comando): la prende il worker
    in_corso = "in_corso"          # scansione della cartella
    in_analisi = "in_analisi"      # file importati: si aspettano le analisi del lotto
    concluso = "concluso"          # analisi chiuse e collegamenti ricalcolati (o prova conclusa)
    errore = "errore"              # cartella non disponibile o guasto: si può riprendere


class TipoCollegamentoDoc(StrEnum):
    protocollo = "protocollo"                              # richiamato = proprio, o stesso proprio (numero e anno)
    protocollo_anno_dedotto = "protocollo_anno_dedotto"    # stesso numero, anno mancante/dedotto, date entro 18 mesi
    stesso_luogo = "stesso_luogo"                          # stesso comune e indirizzo, date entro 6 mesi: proposta


class StatoCollegamentoDoc(StrEnum):
    automatico = "automatico"      # dal ricalcolo; conta per le pratiche
    proposto = "proposto"          # da confermare: non unisce nulla
    confermato = "confermato"      # deciso da una persona: il ricalcolo non lo tocca
    rimosso = "rimosso"            # deciso da una persona: il ricalcolo non lo ricrea
