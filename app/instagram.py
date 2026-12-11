"""Cliente da Graph API do Instagram (login pelo Facebook, token de usuário do sistema).

Autenticação: token que não expira + appsecret_proof (opcional) em toda chamada. A publicação segue o
fluxo da Meta: criar container de mídia, esperar ficar pronto e então publicar.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
from typing import Any, Awaitable, Callable

import httpx

log = logging.getLogger("mcp-instagram")

BASE = "https://graph.facebook.com"

CODIGOS_LIMITE = {4, 17, 32, 613, 80001, 80002, 80003, 80004, 80006}

DICAS_SUBCODIGO = {
    2207009: " A proporção da imagem está fora do aceito (entre 4:5 e 1,91:1 no feed).",
    2207026: " Formato de vídeo não suportado (use MP4 com H.264 e áudio AAC).",
    2207027: " A mídia ainda não está pronta para publicar; tente de novo em instantes.",
    2207032: " A Meta falhou ao criar a mídia; refaça a criação.",
}

EXT_VIDEO = (".mp4", ".mov", ".m4v", ".webm")


class ErroIG(Exception):
    """Mensagem já segura para mostrar (sem token)."""


def so_id(valor: str, campo: str = "id") -> str:
    v = str(valor or "").strip()
    if not re.fullmatch(r"\d{5,25}", v):
        raise ErroIG(f"{campo} inválido: '{valor}'. Deve ser só números (veja em posts ou comentarios).")
    return v


def id_fb(valor: str, campo: str = "id") -> str:
    """IDs do Facebook são números, com '_' entre a Página/post e o comentário (ex.: 123_456)."""
    v = str(valor or "").strip()
    if not re.fullmatch(r"\d{5,25}(_\d{3,25})?", v):
        raise ErroIG(f"{campo} inválido: '{valor}'. Pegue o id em comentarios_facebook.")
    return v


def eh_video(url: str) -> bool:
    u = (url or "").lower().split("?", 1)[0]
    return u.endswith(EXT_VIDEO) or "/video/upload/" in u


class Instagram:
    def __init__(self, token: str, app_secret: str = "", versao: str = "v26.0", base: str = BASE):
        self._token, self._segredo = token, app_secret
        self.versao = versao if versao.startswith("v") else f"v{versao}"
        self._http = httpx.AsyncClient(base_url=f"{base}/{self.versao}", timeout=60.0,
                                       headers={"Accept": "application/json"})

    async def fechar(self) -> None:
        await self._http.aclose()

    def _prova(self) -> str:
        return hmac.new(self._segredo.encode(), self._token.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _valor(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        return str(v)

    async def chamar(self, metodo: str, caminho: str, params: dict | None = None, corpo: dict | None = None,
                     token: str | None = None) -> Any:
        params = {k: self._valor(v) for k, v in (params or {}).items() if v not in (None, "")}
        dados = {k: self._valor(v) for k, v in (corpo or {}).items() if v not in (None, "")}
        tk = token or self._token
        auth = {"access_token": tk}
        if self._segredo:
            auth["appsecret_proof"] = hmac.new(self._segredo.encode(), tk.encode(), hashlib.sha256).hexdigest()
        consulta = {**params, **auth} if metodo in ("GET", "DELETE") else {**auth}
        r = await self._http.request(metodo, "/" + caminho.lstrip("/"), params=consulta,
                                     data=dados if metodo == "POST" else None)
        try:
            resposta = r.json() if r.content else None
        except ValueError:
            resposta = r.text
        if r.status_code >= 400 or (isinstance(resposta, dict) and "error" in resposta):
            raise ErroIG(self._explicar(r.status_code, resposta, metodo, caminho))
        return resposta

    @staticmethod
    def _explicar(status: int, dados: Any, metodo: str, caminho: str) -> str:
        e = (dados or {}).get("error", {}) if isinstance(dados, dict) else {}
        codigo, sub = e.get("code"), e.get("error_subcode")
        msg = e.get("error_user_msg") or e.get("message") or ""
        dica = ""
        if codigo in CODIGOS_LIMITE:
            dica = " Limite de chamadas da Meta atingido: espere alguns minutos e tente de novo."
        elif codigo == 190:
            dica = (" O token expirou ou foi revogado. Gere um novo token do usuário do sistema "
                    "(Configurações do negócio > Usuários do sistema) e atualize IG_ACCESS_TOKEN no ambiente.")
        elif codigo in (10, 200, 299) or status == 403:
            dica = (" Falta permissão: confira se o usuário do sistema tem a conta do Instagram e a Página atribuídas "
                    "com controle total e se o token foi gerado com instagram_basic, instagram_content_publish, "
                    "instagram_manage_comments, instagram_manage_insights, pages_show_list e pages_read_engagement.")
        elif codigo == 100:
            dica = " Parâmetro inválido ou campo/métrica que não existe para este tipo de mídia ou nesta versão da API."
        dica += DICAS_SUBCODIGO.get(sub, "")
        log.info("erro meta %s em %s %s (code=%s sub=%s)", status, metodo, caminho, codigo, sub)
        return f"A Meta respondeu {status} em {metodo} {caminho}. {str(msg)[:500]}{dica}".strip()

    async def get(self, caminho: str, params: dict | None = None) -> Any:
        return await self.chamar("GET", caminho, params)

    async def post(self, caminho: str, corpo: dict | None = None) -> Any:
        return await self.chamar("POST", caminho, corpo=corpo)

    async def delete(self, caminho: str) -> Any:
        return await self.chamar("DELETE", caminho)

    async def todos(self, caminho: str, params: dict | None = None, limite: int = 100) -> list[dict]:
        """Segue a paginação (cursor 'after') até `limite` itens."""
        itens: list[dict] = []
        params = dict(params or {})
        params.setdefault("limit", min(50, limite))
        while len(itens) < limite:
            dados = await self.get(caminho, params)
            if not isinstance(dados, dict):
                break
            itens.extend(i for i in dados.get("data", []) if isinstance(i, dict))
            depois = ((dados.get("paging") or {}).get("cursors") or {}).get("after")
            if not depois or not (dados.get("paging") or {}).get("next"):
                break
            params["after"] = depois
        return itens[:limite]

    # ------------------------------------------------------------ conta

    async def achar_conta(self, usuario: str = "", ig_id: str = "") -> dict:
        """Devolve {'id', 'username', 'pagina'} da conta do Instagram ligada às Páginas deste token."""
        if ig_id:
            d = await self.get(so_id(ig_id, "IG_USER_ID"), {"fields": "id,username"})
            return {"id": str(d.get("id")), "username": d.get("username"), "pagina": None}
        paginas = await self.todos("me/accounts", {"fields": "name,instagram_business_account{id,username}"}, 100)
        contas = [{"id": str(p["instagram_business_account"]["id"]),
                   "username": p["instagram_business_account"].get("username"), "pagina": p.get("name")}
                  for p in paginas if p.get("instagram_business_account")]
        if not contas:
            raise ErroIG("Nenhuma conta do Instagram apareceu nas Páginas deste token. Confira: (1) o @ é conta "
                         "Profissional e está vinculado à Página no Facebook; (2) no Meta Business, o usuário do sistema "
                         "tem a Página e a conta do Instagram atribuídas com controle total; (3) o token foi gerado com "
                         "pages_show_list e instagram_basic. Se preferir, defina IG_USER_ID com o id numérico da conta.")
        alvo = (usuario or "").lstrip("@").lower()
        if alvo:
            for c in contas:
                if (c["username"] or "").lower() == alvo:
                    return c
            nomes = ", ".join(f"@{c['username']}" for c in contas)
            raise ErroIG(f"Não achei @{alvo} entre as contas deste token (achei: {nomes}).")
        return contas[0]

    # ------------------------------------------------------------ publicação

    async def limite_publicacao(self, ig_id: str) -> dict:
        d = await self.get(f"{ig_id}/content_publishing_limit", {"fields": "config,quota_usage"})
        item = ((d or {}).get("data") or [{}])[0]
        cfg = item.get("config") or {}
        return {"usadas_24h": item.get("quota_usage"), "limite_24h": cfg.get("quota_total"),
                "janela_s": cfg.get("quota_duration")}

    async def _esperar(self, container: str, limite_s: int) -> None:
        passado = 0
        while True:
            d = await self.get(container, {"fields": "status_code,status"})
            codigo = (d or {}).get("status_code")
            if codigo in ("FINISHED", "PUBLISHED"):
                return
            if codigo in ("ERROR", "EXPIRED"):
                raise ErroIG(f"A Meta recusou a mídia ({codigo}): {(d or {}).get('status', '')}".strip())
            if passado >= limite_s:
                raise ErroIG("A mídia demorou demais para ficar pronta na Meta (vídeos grandes podem levar minutos). "
                             "Nada foi publicado; tente de novo.")
            await asyncio.sleep(5)
            passado += 5

    @staticmethod
    def _tags(marcar: list[dict] | None) -> str | None:
        if not marcar:
            return None
        saida = []
        for t in marcar:
            u = str(t.get("username") or "").lstrip("@")
            if not u:
                continue
            saida.append({"username": u, "x": float(t.get("x", 0.5)), "y": float(t.get("y", 0.5))})
        return json.dumps(saida) if saida else None

    async def publicar_payload(self, ig_id: str, p: dict, creation_id: str = "",
                               ao_criar: Callable[[str], None] | None = None) -> dict:
        """Cria o container, espera ficar pronto e publica. `creation_id` permite retomar sem duplicar."""
        tipo = p["tipo"]
        if not creation_id:
            creation_id = await self._criar_container(ig_id, p)
            if ao_criar:
                ao_criar(creation_id)
        limite = 600 if (tipo == "reels" or any(eh_video(m) for m in p["midias"])) else 90
        await self._esperar(creation_id, limite)
        for tentativa in range(4):
            try:
                d = await self.post(f"{ig_id}/media_publish", {"creation_id": creation_id})
                break
            except ErroIG:
                if tentativa == 3:
                    raise
                await asyncio.sleep(5)
        media_id = str((d or {}).get("id"))
        info = {}
        try:
            info = await self.get(media_id, {"fields": "permalink,media_type,timestamp"})
        except ErroIG:
            pass
        return {"media_id": media_id, "link": (info or {}).get("permalink"), "tipo": tipo}

    async def _criar_container(self, ig_id: str, p: dict) -> str:
        tipo, midias = p["tipo"], p["midias"]
        legenda = p.get("legenda") or ""
        tags = self._tags(p.get("marcar_usuarios"))
        local = p.get("localizacao_id") or None
        if tipo == "foto":
            d = await self.post(f"{ig_id}/media", {"image_url": midias[0], "caption": legenda, "alt_text": p.get("alt_texto"),
                                                   "location_id": local, "user_tags": tags})
        elif tipo == "reels":
            d = await self.post(f"{ig_id}/media", {"media_type": "REELS", "video_url": midias[0], "caption": legenda,
                                                   "share_to_feed": p.get("compartilhar_no_feed", True),
                                                   "cover_url": p.get("capa_url"), "location_id": local, "user_tags": tags})
        elif tipo == "story":
            campo = "video_url" if eh_video(midias[0]) else "image_url"
            d = await self.post(f"{ig_id}/media", {"media_type": "STORIES", campo: midias[0], "user_tags": tags})
        elif tipo == "carrossel":
            filhos = []
            for m in midias:
                video = eh_video(m)
                corpo = {"is_carousel_item": True, "media_type": "VIDEO" if video else None,
                         "video_url" if video else "image_url": m}
                if not video:
                    corpo["alt_text"] = p.get("alt_texto")
                f = await self.post(f"{ig_id}/media", corpo)
                filhos.append(str(f["id"]))
            for f in filhos:  # filhos de vídeo demoram para processar
                await self._esperar(f, 600)
            d = await self.post(f"{ig_id}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos),
                                                   "caption": legenda, "location_id": local})
        else:
            raise ErroIG(f"Tipo de publicação desconhecido: {tipo}")
        return str((d or {}).get("id"))

    # ------------------------------------------------------------ Facebook (Páginas)

    async def paginas_fb(self) -> list[dict]:
        """Páginas do token com o token próprio de cada uma (necessário para postar como a Página)."""
        return await self.todos("me/accounts", {"fields": "id,name,access_token"}, 100)

    async def achar_pagina_fb(self, nome: str) -> dict:
        alvo = (nome or "").strip().lower()
        paginas = await self.paginas_fb()
        for p in paginas:
            if alvo and (alvo == str(p.get("id")) or alvo == (p.get("name") or "").lower()):
                return p
        for p in paginas:
            if alvo and alvo in (p.get("name") or "").lower():
                return p
        nomes = ", ".join(p.get("name") or "?" for p in paginas) or "nenhuma"
        raise ErroIG(f"Não achei a Página '{nome}' neste token (achei: {nomes}).")

    async def publicar_facebook(self, pagina: dict, p: dict) -> dict:
        """Publica o mesmo conteúdo numa Página do Facebook. foto, carrossel (várias fotos) e reels (vídeo)."""
        tipo, midias, texto = p["tipo"], p["midias"], p.get("legenda") or ""
        pid, tk = str(pagina["id"]), pagina.get("access_token")
        if not tk:
            raise ErroIG(f"A Meta não devolveu o token da Página {pagina.get('name')}: falta pages_manage_posts ou "
                         "a Página não está atribuída ao usuário do sistema com controle total.")
        if tipo == "story":
            raise ErroIG("Story não é publicado em Página do Facebook por esta API.")
        if tipo == "foto":
            if eh_video(midias[0]):
                raise ErroIG("Foto no Facebook precisa ser imagem.")
            d = await self.chamar("POST", f"{pid}/photos", corpo={"url": midias[0], "message": texto, "published": True},
                                  token=tk)
            post_id = str((d or {}).get("post_id") or (d or {}).get("id"))
        elif tipo == "carrossel":
            if any(eh_video(m) for m in midias):
                raise ErroIG("Álbum no Facebook só aceita imagens aqui; este carrossel tem vídeo.")
            fotos = []
            for m in midias:
                f = await self.chamar("POST", f"{pid}/photos", corpo={"url": m, "published": False}, token=tk)
                fotos.append({"media_fbid": str(f["id"])})
            d = await self.chamar("POST", f"{pid}/feed", corpo={"message": texto, "attached_media": fotos}, token=tk)
            post_id = str((d or {}).get("id"))
        elif tipo == "reels":
            d = await self.chamar("POST", f"{pid}/videos", corpo={"file_url": midias[0], "description": texto}, token=tk)
            post_id = str((d or {}).get("id"))
        else:
            raise ErroIG(f"Tipo de publicação desconhecido: {tipo}")
        return {"pagina": pagina.get("name"), "post_id": post_id, "link": f"https://www.facebook.com/{post_id}"}

    async def comentarios_fb(self, pagina: dict, posts: int = 5, por_post: int = 25) -> list[dict]:
        """Posts recentes da Página com os comentários e se a própria Página já respondeu."""
        tk = pagina.get("access_token")
        if not tk:
            raise ErroIG(f"Sem token da Página {pagina.get('name')}: falta pages_read_engagement/pages_read_user_content.")
        campos = (f"id,message,created_time,permalink_url,comments.limit({por_post}).order(reverse_chronological)"
                  "{id,message,created_time,from{id,name},comment_count,"
                  "comments.limit(10){id,message,from{id,name}}}")
        d = await self.chamar("GET", f"{pagina['id']}/posts", {"fields": campos, "limit": posts}, token=tk)
        saida = []
        for p in (d or {}).get("data", []):
            coms = []
            for c in ((p.get("comments") or {}).get("data") or []):
                resp = ((c.get("comments") or {}).get("data") or [])
                coms.append({"comentario_id": c.get("id"), "de": (c.get("from") or {}).get("name"),
                             "de_id": (c.get("from") or {}).get("id"), "texto": c.get("message"),
                             "quando": c.get("created_time"),
                             "respondido_pela_pagina": any((r.get("from") or {}).get("id") == str(pagina["id"]) for r in resp)})
            saida.append({"post_id": p.get("id"), "texto": (p.get("message") or "")[:200], "quando": p.get("created_time"),
                          "link": p.get("permalink_url"), "comentarios": coms})
        return saida

    async def responder_fb(self, pagina: dict, comentario_id: str, texto: str) -> dict:
        return await self.chamar("POST", f"{id_fb(comentario_id, 'comentario_id')}/comments", corpo={"message": texto},
                                 token=pagina.get("access_token"))

    async def ocultar_fb(self, pagina: dict, comentario_id: str, ocultar: bool = True) -> dict:
        return await self.chamar("POST", id_fb(comentario_id, "comentario_id"), corpo={"is_hidden": ocultar},
                                 token=pagina.get("access_token"))
