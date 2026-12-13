"""Microsoft Graph finto in memoria (httpx.MockTransport), condiviso dalle prove del client e da quelle integrate."""
import re
import uuid

import httpx


class GraphFinto:
    """Quanto basta di Microsoft Graph: cartelle, file, caricamento semplice e a blocchi, spostamenti, elenco."""

    def __init__(self, pagina: int = 100):
        self.voci: dict[str, dict] = {"RADICE": {"id": "RADICE", "nome": None, "padre": None, "cartella": True}}
        self.pagina = pagina
        self.sessioni: dict[str, dict] = {}
        self.richieste: list[tuple[str, str]] = []
        self.token_emessi = 0
        self.da_fallire: list[int] = []           # stati da restituire alle prossime richieste a Graph
        self.intestazioni_download: list[dict] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.gestisci))

    # --- struttura -------------------------------------------------------------------------------------
    def _figli(self, padre: str):
        return [v for v in self.voci.values() if v["padre"] == padre]

    def _percorso(self, percorso: str):
        attuale = "RADICE"
        for parte in [p for p in percorso.split("/") if p]:
            trovato = [v for v in self._figli(attuale) if v["nome"] == parte]
            if not trovato:
                return None
            attuale = trovato[0]["id"]
        return self.voci[attuale]

    def _nuovo(self, padre: str, nome: str, *, cartella=False, contenuto=b"", conflitto="rename"):
        esistente = [v for v in self._figli(padre) if v["nome"] == nome]
        if esistente and conflitto == "replace" and not cartella:
            esistente[0]["contenuto"] = contenuto
            esistente[0]["etag"] = uuid.uuid4().hex
            return esistente[0]
        if esistente and not cartella:
            base, punto, ext = nome.rpartition(".")
            n = 1
            while any(v["nome"] == f"{base} {n}.{ext}" for v in self._figli(padre)):
                n += 1
            nome = f"{base} {n}.{ext}"
        v = {"id": uuid.uuid4().hex[:12].upper(), "nome": nome, "padre": padre, "cartella": cartella,
             "contenuto": contenuto, "etag": uuid.uuid4().hex}
        self.voci[v["id"]] = v
        return v

    def _crea_percorso(self, percorso: str):
        attuale = "RADICE"
        for parte in [p for p in percorso.split("/") if p]:
            trovato = [v for v in self._figli(attuale) if v["nome"] == parte]
            attuale = trovato[0]["id"] if trovato else self._nuovo(attuale, parte, cartella=True)["id"]
        return attuale

    def _json(self, v: dict) -> dict:
        d = {"id": v["id"], "name": v["nome"], "parentReference": {"id": v["padre"]}, "eTag": v.get("etag", ""),
             "lastModifiedDateTime": v.get("modificato", "2026-12-06T10:00:00Z")}
        if v["cartella"]:
            d["folder"] = {}
        else:
            d["file"] = {}
            d["size"] = len(v["contenuto"])
        return d

    # --- percorsi di file nel contenuto, per i test ---------------------------------------------------------
    def percorso_di(self, id_: str) -> str:
        parti = []
        while id_ != "RADICE":
            parti.append(self.voci[id_]["nome"])
            id_ = self.voci[id_]["padre"]
        return "/".join(reversed(parti))

    def file(self) -> dict[str, bytes]:
        return {self.percorso_di(v["id"]): v["contenuto"] for v in self.voci.values() if not v["cartella"]}

    # --- HTTP ----------------------------------------------------------------------------------------------------
    def gestisci(self, req: httpx.Request) -> httpx.Response:
        url, metodo, percorso = str(req.url), req.method, req.url.path
        self.richieste.append((metodo, percorso))
        if "login.microsoftonline.com" in url:
            self.token_emessi += 1
            return httpx.Response(200, json={"access_token": f"token{self.token_emessi}", "expires_in": 3600})
        if url.startswith("https://download.fake/"):
            self.intestazioni_download.append(dict(req.headers))
            return httpx.Response(200, content=self.voci[percorso.strip("/")]["contenuto"])
        if url.startswith("https://upload.fake/"):
            return self._sessione(req, percorso.strip("/"))
        if self.da_fallire:
            stato = self.da_fallire.pop(0)
            return httpx.Response(stato, headers={"Retry-After": "0"}, json={"error": {}})
        if "Bearer token" not in req.headers.get("Authorization", ""):
            return httpx.Response(401, json={})
        p = percorso.removeprefix("/v1.0")
        if p.startswith("/sites/SITO/drives"):
            return httpx.Response(200, json={"value": [{"id": "ALTRA", "name": "Altra"}, {"id": "UNITA", "name": "Documenti"}]})
        if p.startswith("/sites/"):
            return httpx.Response(200, json={"id": "SITO"})
        if not p.startswith("/drives/UNITA"):
            return httpx.Response(404, json={})
        p = p.removeprefix("/drives/UNITA")
        conflitto = req.url.params.get("@microsoft.graph.conflictBehavior", "rename")
        if m := re.fullmatch(r"/root:/(.+?):/content", p):
            if metodo == "PUT":
                cartella, _, nome = m.group(1).rpartition("/")
                v = self._nuovo(self._crea_percorso(cartella), nome, contenuto=req.content, conflitto=conflitto)
                return httpx.Response(201, json=self._json(v))
        if m := re.fullmatch(r"/root:/(.+?):/createUploadSession", p):
            cartella, _, nome = m.group(1).rpartition("/")
            sid = f"S{len(self.sessioni)}"
            self.sessioni[sid] = {"padre": self._crea_percorso(cartella), "nome": nome, "pezzi": [], "intervalli": []}
            return httpx.Response(200, json={"uploadUrl": f"https://upload.fake/{sid}"})
        if m := re.fullmatch(r"/root:/(.+)", p):
            v = self._percorso(m.group(1))
            return httpx.Response(200, json=self._json(v)) if v else httpx.Response(404, json={})
        if re.fullmatch(r"/(root|items/[^/]+)/children", p) and metodo == "POST":
            padre = "RADICE" if p.startswith("/root") else p.split("/")[2]
            corpo = req.read() and __import__("json").loads(req.content)
            if any(v["nome"] == corpo["name"] for v in self._figli(padre)):
                return httpx.Response(409, json={})
            return httpx.Response(201, json=self._json(self._nuovo(padre, corpo["name"], cartella=True)))
        if m := re.fullmatch(r"/items/([^/]+)/children", p):
            figli = sorted(self._figli(m.group(1)), key=lambda v: v["nome"])
            inizio = int(req.url.params.get("salta", "0"))
            pezzo = figli[inizio:inizio + self.pagina]
            corpo = {"value": [self._json(v) for v in pezzo]}
            if inizio + self.pagina < len(figli):
                corpo["@odata.nextLink"] = f"{GRAPH_BASE}/drives/UNITA/items/{m.group(1)}/children?salta={inizio + self.pagina}"
            return httpx.Response(200, json=corpo)
        if m := re.fullmatch(r"/items/([^/]+):/(.+?):/content", p):
            v = self._nuovo(m.group(1), m.group(2), contenuto=req.content, conflitto=conflitto)
            return httpx.Response(200, json=self._json(v))
        if m := re.fullmatch(r"/items/([^/]+)/content", p):
            v = self.voci.get(m.group(1))
            if not v:
                return httpx.Response(404, json={})
            return httpx.Response(302, headers={"Location": f"https://download.fake/{v['id']}"})
        if m := re.fullmatch(r"/items/([^/]+)", p):
            v = self.voci.get(m.group(1))
            if metodo == "DELETE":
                self.voci.pop(m.group(1), None)
                return httpx.Response(204 if v else 404)
            if not v:
                return httpx.Response(404, json={})
            if metodo == "PATCH":
                v["padre"] = __import__("json").loads(req.content)["parentReference"]["id"]
            return httpx.Response(200, json=self._json(v))
        return httpx.Response(400, json={"percorso": p})

    def _sessione(self, req: httpx.Request, sid: str) -> httpx.Response:
        s = self.sessioni[sid]
        if req.method == "DELETE":
            self.sessioni.pop(sid)
            return httpx.Response(204)
        assert "Authorization" not in req.headers          # l'indirizzo di caricamento è già autorizzato
        intervallo = req.headers["Content-Range"]
        s["intervalli"].append(intervallo)
        s["pezzi"].append(req.content)
        da, a, totale = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", intervallo).groups())
        if a + 1 < totale:
            return httpx.Response(202, json={})
        v = self._nuovo(s["padre"], s["nome"], contenuto=b"".join(s["pezzi"]))
        return httpx.Response(201, json=self._json(v))


GRAPH_BASE = "https://graph.microsoft.com/v1.0"
