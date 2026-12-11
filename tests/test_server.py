import asyncio
import os
import tempfile
import time
import unittest

_tmp = tempfile.mkdtemp()
os.environ.setdefault("MCP_SECRET", "x" * 32)
os.environ.setdefault("IG_ACCESS_TOKEN", "EA" + "A" * 50)
os.environ["AUDITORIA_ARQUIVO"] = os.path.join(_tmp, "auditoria.jsonl")
os.environ["FILA_ARQUIVO"] = os.path.join(_tmp, "fila.db")
os.environ["LIMITE_POSTS_DIA"] = "3"

from app import server as s  # noqa: E402
from app.fila import Fila  # noqa: E402
from app.instagram import ErroIG, Instagram, eh_video, so_id  # noqa: E402
from app.seguranca import mascarar  # noqa: E402


def rodar(coro):
    return asyncio.run(coro)


class Utilidades(unittest.TestCase):
    def test_so_id(self):
        self.assertEqual(so_id("12345678901234567"), "12345678901234567")
        with self.assertRaises(ErroIG):
            so_id("1; DROP")
        with self.assertRaises(ErroIG):
            so_id("123")

    def test_eh_video(self):
        self.assertTrue(eh_video("https://x.com/a.mp4?x=1"))
        self.assertTrue(eh_video("https://res.cloudinary.com/d/video/upload/v1/a"))
        self.assertFalse(eh_video("https://x.com/a.jpg"))

    def test_periodo_e_janela(self):
        a, b = s._periodo("7d")
        self.assertEqual((s.date.fromisoformat(b) - s.date.fromisoformat(a)).days, 6)
        with self.assertRaises(ErroIG):
            s._periodo("banana")
        since, until = s._janela_unix("7d", "", "")
        self.assertEqual((until - since) // 86400, 7)
        with self.assertRaises(ErroIG):
            s._janela_unix("90d", "", "")

    def test_parse_quando(self):
        ts, rotulo = s._parse_quando(time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 86400 * 2)))
        self.assertGreater(ts, time.time())
        self.assertRegex(rotulo, r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}")
        with self.assertRaises(ErroIG):
            s._parse_quando("2020-01-01 10:00")
        with self.assertRaises(ErroIG):
            s._parse_quando("amanhã")
        with self.assertRaises(ErroIG):
            s._parse_quando("2099-01-01 10:00")

    def test_texto_ok(self):
        self.assertEqual(s._texto_ok(" oi "), "oi")
        with self.assertRaises(ErroIG):
            s._texto_ok("")
        with self.assertRaises(ErroIG):
            s._texto_ok("a" * 2201)
        with self.assertRaises(ErroIG):
            s._texto_ok(" ".join(f"#t{i}" for i in range(31)))

    def test_cloudinary_jpg(self):
        u, mudou = s._cloudinary_jpg("https://res.cloudinary.com/demo/image/upload/v1/marca/banner.png")
        self.assertTrue(mudou)
        self.assertIn("/image/upload/f_jpg,q_90/", u)
        self.assertTrue(u.endswith("banner.jpg"))
        self.assertFalse(s._cloudinary_jpg("https://res.cloudinary.com/demo/image/upload/v1/a.jpg")[1])
        self.assertFalse(s._cloudinary_jpg("https://outro.com/a.png")[1])

    def test_hashtag(self):
        self.assertEqual(s._hashtag_ok("#SiteParaSalão"), "siteparasalão")
        with self.assertRaises(ErroIG):
            s._hashtag_ok("duas palavras")

    def test_mascarar_token_instagram(self):
        d = mascarar({"access_token": "EAAB" + "x" * 50, "texto": "token IG" + "B" * 50})
        self.assertTrue(d["access_token"].startswith("••••"))
        self.assertNotIn("BBBB", d["texto"])

    def test_erro_explicado(self):
        self.assertIn("token expirou", Instagram._explicar(400, {"error": {"code": 190, "message": "x"}}, "GET", "me"))
        self.assertIn("proporção", Instagram._explicar(400, {"error": {"code": 100, "error_subcode": 2207009,
                                                                       "message": "x"}}, "POST", "1/media"))


class FilaTeste(unittest.TestCase):
    def setUp(self):
        self.f = Fila(os.path.join(tempfile.mkdtemp(), "f.db"))
        self.p = {"tipo": "foto", "midias": ["https://x.com/a.jpg"], "legenda": "oi"}

    def test_ciclo(self):
        agora = time.time()
        id_ = self.f.agendar(self.p, agora - 10)
        self.assertTrue(id_.startswith("AG-"))
        item = self.f.pegar_vencido(agora)
        self.assertEqual(item["id"], id_)
        self.assertIsNone(self.f.pegar_vencido(agora))  # já está 'publicando'
        self.f.concluir(id_, {"media_id": "1"})
        self.assertEqual(self.f.ver(id_)["status"], "publicado")

    def test_futuro_nao_pega(self):
        self.f.agendar(self.p, time.time() + 3600)
        self.assertIsNone(self.f.pegar_vencido())

    def test_falhar_tenta_de_novo_e_desiste(self):
        id_ = self.f.agendar(self.p, time.time() - 10)
        self.f.pegar_vencido()
        self.assertEqual(self.f.falhar(id_, "erro", max_tentativas=2, espera_s=0), "agendado")
        self.f.pegar_vencido(time.time() + 1)
        self.assertEqual(self.f.falhar(id_, "erro", max_tentativas=2, espera_s=0), "falhou")

    def test_cancelar_so_agendado(self):
        id_ = self.f.agendar(self.p, time.time() + 3600)
        self.assertTrue(self.f.cancelar(id_))
        self.assertFalse(self.f.cancelar(id_))

    def test_recuperar_travado(self):
        id_ = self.f.agendar(self.p, time.time() - 10)
        self.f.pegar_vencido()
        self.assertEqual(self.f.recuperar_travados(apos_s=-1), 1)
        self.assertEqual(self.f.ver(id_)["status"], "agendado")

    def test_contagens(self):
        self.f.registrar_publicada("1", "manual")
        self.assertEqual(self.f.contar_publicadas(time.time() - 60), 1)
        self.f.registrar_hashtag("Marca")
        self.assertEqual(self.f.hashtags_recentes(time.time() - 60), {"marca"})


class FakeIG(Instagram):
    """Instagram sem rede: registra as chamadas e responde como a Meta responderia."""

    def __init__(self):
        super().__init__("EA" + "A" * 50)
        self.chamadas = []
        self.n = 100

    async def get(self, caminho, params=None):
        self.chamadas.append(("GET", caminho, params))
        if caminho.endswith("/comments") or caminho.endswith("/tags"):
            return {"data": []}
        if (params or {}).get("fields") == "status_code,status":
            return {"status_code": "FINISHED"}
        return {"id": caminho, "permalink": "https://instagram.com/p/x", "username": "minhaconta"}

    async def post(self, caminho, corpo=None):
        self.chamadas.append(("POST", caminho, corpo))
        self.n += 1
        return {"id": str(10000000 + self.n)}

    async def delete(self, caminho):
        self.chamadas.append(("DELETE", caminho, None))
        return {"success": True}

    async def paginas_fb(self):
        return [{"id": "111", "name": "MinhaPagina", "access_token": "PAG1"},
                {"id": "222", "name": "OutraPagina", "access_token": "PAG2"}]

    async def chamar(self, metodo, caminho, params=None, corpo=None, token=None):
        self.chamadas.append(("FB-" + metodo, caminho, corpo, token))
        self.n += 1
        if self.falhar_fb:
            raise s.ErroIG("sem permissão")
        return {"id": str(20000000 + self.n), "post_id": f"p_{self.n}"}

    falhar_fb = False

    async def comentarios_fb(self, pagina, posts=5, por_post=25):
        return [{"post_id": "p1", "comentarios": [
            {"comentario_id": "1234567_8901234", "de": "Ana", "de_id": "9", "texto": "quanto custa?", "respondido_pela_pagina": False},
            {"comentario_id": "c2", "de": "Léo", "de_id": "8", "texto": "top", "respondido_pela_pagina": True}]}]


class Fluxos(unittest.TestCase):
    def setUp(self):
        self.fake = FakeIG()
        self.orig = (s.ig, s._checar_midia, dict(s._conta_cache), s.fila)
        s.ig = self.fake
        s.fila = Fila(os.path.join(tempfile.mkdtemp(), "f.db"))
        s._conta_cache["c"] = {"id": "22222222222222222", "username": "minhaconta", "pagina": "MinhaPagina"}

        async def midia(url, video):
            return url, []

        s._checar_midia = midia

    def tearDown(self):
        s.ig, s._checar_midia, cache, s.fila = self.orig
        s._conta_cache.clear()
        s._conta_cache.update(cache)

    def codigo(self, previa):
        import re
        return re.search(r"EP-[A-Z0-9]{5}", previa).group(0)

    def test_publicar_foto_exige_confirmacao(self):
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "Legenda #marca"))
        self.assertIn("PRÉVIA", previa)
        self.assertEqual([c for c in self.fake.chamadas if c[0] == "POST"], [])  # nada foi publicado ainda
        r = rodar(s.confirmar_acao(self.codigo(previa)))
        self.assertIn("Feito", r)
        posts = [c for c in self.fake.chamadas if c[0] == "POST"]
        self.assertTrue(posts[0][1].endswith("/media"))
        self.assertEqual(posts[0][2]["image_url"], "https://x.com/a.jpg")
        self.assertTrue(posts[1][1].endswith("/media_publish"))
        self.assertEqual(s.fila.contar_publicadas(time.time() - 60), 1)

    def fb(self):
        return [c for c in self.fake.chamadas if c[0].startswith("FB-")]

    def test_foto_instagram_e_duas_paginas(self):
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi", facebook=["minhapagina", "outrapagina"]))
        self.assertIn("Facebook: MinhaPagina", previa)
        self.assertIn("Facebook: OutraPagina", previa)
        self.assertEqual(self.fb(), [])
        rodar(s.confirmar_acao(self.codigo(previa)))
        fb = self.fb()
        self.assertEqual([c[1] for c in fb], ["111/photos", "222/photos"])
        self.assertEqual([c[3] for c in fb], ["PAG1", "PAG2"])
        self.assertEqual(fb[0][2]["url"], "https://x.com/a.jpg")

    def test_so_facebook_nao_toca_no_instagram(self):
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi", facebook=["outrapagina"], instagram=False))
        rodar(s.confirmar_acao(self.codigo(previa)))
        self.assertEqual([c for c in self.fake.chamadas if c[0] == "POST"], [])
        self.assertEqual(len(self.fb()), 1)

    def test_carrossel_no_facebook_usa_fotos_nao_publicadas_e_feed(self):
        previa = rodar(s.preparar_publicacao("carrossel", ["https://x.com/1.jpg", "https://x.com/2.jpg"], "oi",
                                             facebook=["MinhaPagina"], instagram=False))
        rodar(s.confirmar_acao(self.codigo(previa)))
        fb = self.fb()
        self.assertEqual([c[1] for c in fb], ["111/photos", "111/photos", "111/feed"])
        self.assertIs(fb[0][2]["published"], False)
        self.assertEqual(len(fb[2][2]["attached_media"]), 2)

    def test_falha_no_facebook_nao_esconde_o_instagram(self):
        self.fake.falhar_fb = True
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi", facebook=["MinhaPagina"]))
        r = rodar(s.confirmar_acao(self.codigo(previa)))
        self.assertIn("facebook_falhou", r)
        self.assertIn("media_id", r)
        self.assertEqual(s.fila.contar_publicadas(time.time() - 60), 1)

    def test_story_no_facebook_e_recusado_e_pagina_inexistente(self):
        self.assertIn("Story", rodar(s.preparar_publicacao("story", ["https://x.com/a.jpg"], facebook=["MinhaPagina"])))
        self.assertIn("Não achei a Página", rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi", facebook=["Inexistente"])))

    def test_comentarios_facebook_filtra_sem_resposta(self):
        r = rodar(s.comentarios_facebook("MinhaPagina", so_sem_resposta=True))
        self.assertIn("1234567_8901234", r)
        self.assertNotIn("quanto custa" if False else "top", r)

    def test_responder_comentario_facebook_exige_confirmacao(self):
        previa = rodar(s.preparar_responder_comentario_facebook("MinhaPagina", "1234567_8901234", "Chama no WhatsApp!"))
        self.assertIn("PRÉVIA", previa)
        self.assertEqual([c for c in self.fb() if c[0] == "FB-POST"], [])  # só leu, nada foi enviado
        rodar(s.confirmar_acao(self.codigo(previa)))
        env = [c for c in self.fb() if c[0] == "FB-POST"]
        self.assertEqual(env[0][1], "1234567_8901234/comments")
        self.assertEqual(env[0][3], "PAG1")

    def test_codigo_vale_uma_vez(self):
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi"))
        c = self.codigo(previa)
        rodar(s.confirmar_acao(c))
        self.assertIn("inválido", rodar(s.confirmar_acao(c)))

    def test_cancelar_acao(self):
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi"))
        c = self.codigo(previa)
        self.assertEqual(rodar(s.cancelar_acao(c)), "Cancelada.")
        self.assertIn("inválido", rodar(s.confirmar_acao(c)))

    def test_carrossel_cria_filhos_antes_do_pai(self):
        previa = rodar(s.preparar_publicacao("carrossel", ["https://x.com/1.jpg", "https://x.com/2.jpg", "https://x.com/v.mp4"], "oi"))
        rodar(s.confirmar_acao(self.codigo(previa)))
        posts = [c[2] for c in self.fake.chamadas if c[0] == "POST" and c[1].endswith("/media")]
        self.assertEqual(len(posts), 4)
        self.assertTrue(all(p.get("is_carousel_item") == "true" or p.get("is_carousel_item") is True for p in posts[:3]))
        self.assertEqual(posts[2]["media_type"], "VIDEO")
        self.assertEqual(posts[3]["media_type"], "CAROUSEL")
        self.assertEqual(len(posts[3]["children"].split(",")), 3)

    def test_validacoes(self):
        self.assertIn("aceita 2", rodar(s.preparar_publicacao("carrossel", ["https://x.com/1.jpg"], "oi")))
        self.assertIn("acima de 2200", rodar(s.preparar_publicacao("foto", ["https://x.com/1.jpg"], "a" * 2300)))
        self.assertIn("pelo menos 5 minutos", rodar(s.preparar_publicacao("foto", ["https://x.com/1.jpg"], "oi", quando="2020-01-01 10:00")))

    def test_agendar_so_grava_na_fila_e_publica_no_horario(self):
        quando = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 86400))
        previa = rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "agendado", quando=quando))
        self.assertIn("publica sozinho", previa)
        r = rodar(s.confirmar_acao(self.codigo(previa)))
        self.assertIn("agendado", r)
        self.assertEqual([c for c in self.fake.chamadas if c[0] == "POST"], [])  # ainda não publicou
        item = s.fila.listar("agendado")[0]
        # no horário o agendador publica
        rodar(s._executar_item(self.fake, {"c": s._conta_cache["c"]}, {**item, "quando_utc": time.time() - 5}))
        self.assertEqual(s.fila.ver(item["id"])["status"], "publicado")
        self.assertTrue(any(c[1].endswith("/media_publish") for c in self.fake.chamadas if c[0] == "POST"))

    def test_agendado_muito_atrasado_nao_publica(self):
        id_ = s.fila.agendar({"tipo": "foto", "midias": ["https://x.com/a.jpg"], "legenda": ""}, time.time() - 99999)
        item = s.fila.pegar_vencido()
        rodar(s._executar_item(self.fake, {"c": s._conta_cache["c"]}, item))
        self.assertEqual(s.fila.ver(id_)["status"], "vencido")
        self.assertEqual([c for c in self.fake.chamadas if c[0] == "POST"], [])

    def test_teto_diario(self):
        for _ in range(3):
            s.fila.registrar_publicada("1", "manual")
        self.assertIn("Teto diário", rodar(s.preparar_publicacao("foto", ["https://x.com/a.jpg"], "oi")))

    def test_comentario_e_irreversivel(self):
        previa = rodar(s.preparar_apagar_comentario("11111111111111111"))
        c = self.codigo(previa)
        self.assertIn("IRREVERSÍVEL", previa)
        self.assertIn("irreversível", rodar(s.confirmar_acao(c)))
        self.assertEqual([x for x in self.fake.chamadas if x[0] == "DELETE"], [])
        self.assertIn("Feito", rodar(s.confirmar_acao(c, confirmo_irreversivel=True)))
        self.assertTrue(any(x[0] == "DELETE" for x in self.fake.chamadas))

    def test_responder_comentario(self):
        previa = rodar(s.preparar_responder_comentario("11111111111111111", "Obrigado! 🙌"))
        rodar(s.confirmar_acao(self.codigo(previa)))
        post = [c for c in self.fake.chamadas if c[0] == "POST"][0]
        self.assertTrue(post[1].endswith("/replies"))
        self.assertEqual(post[2]["message"], "Obrigado! 🙌")


class AppHttp(unittest.TestCase):
    def test_segredo_no_caminho(self):
        import httpx

        async def chamar(caminho):
            app = s.criar_app()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                return (await c.get(caminho)).status_code

        self.assertEqual(rodar(chamar("/health")), 200)
        self.assertEqual(rodar(chamar("/")), 404)
        self.assertEqual(rodar(chamar("/errado/mcp")), 404)


class Expiracao(unittest.TestCase):
    def test_codigo_expira(self):
        from app.seguranca import Pendencias

        async def nada():
            return "ok"

        p = Pendencias(validade_s=900)
        acao = p.criar("teste", {}, nada)
        acao.criada_em -= 901
        self.assertIsNone(p.retirar(acao.codigo))


if __name__ == "__main__":
    unittest.main()
