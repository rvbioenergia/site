#!/usr/bin/env python3
"""
RV Bioenergia — Coletor automático de dados de mercado
Roda todo dia útil às 08:00h (Brasília) via GitHub Actions
Fontes: GitHub Datasets (Brent), RSS (notícias),
        Notícias Agrícolas — espelho do CEPEA/ESALQ (etanol hidratado/anidro semanal SP,
        pois cepea.org.br bloqueia scraping automatizado),
        CombustívelBR — dados ANP por capital de UF (paridade etanol x gasolina)
"""

import json
import sys
import re
import unicodedata
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta

OUTPUT_FILE = "dados-mercado.json"

def fetch_url(url, timeout=15):
    headers = {
        'User-Agent': 'Mozilla/5.0 (compatible; RVBioenergia/1.0)',
        'Accept': 'text/html,application/json,*/*',
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode('utf-8', errors='ignore')
    except Exception as e:
        print(f"[ERRO] {url}: {e}")
        return None

def load_existing():
    """Carrega dados existentes para usar como fallback"""
    try:
        with open(OUTPUT_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}

def _serie_brent_yahoo(intervalo="5d"):
    """Série diária do Brent (futuro ICE, BZ=F) via Yahoo Finance. Lista [(YYYY-MM-DD, fechamento)]."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/BZ=F?range={intervalo}&interval=1d"
    content = fetch_url(url)
    if not content:
        return []
    try:
        res = json.loads(content)["chart"]["result"][0]
        off = res.get("meta", {}).get("gmtoffset", 0) or 0
        closes = res["indicators"]["quote"][0]["close"]
        out = []
        for t, v in zip(res["timestamp"], closes):
            if v is None:
                continue
            out.append((datetime.utcfromtimestamp(t + off).strftime("%Y-%m-%d"), round(float(v), 2)))
        return out
    except Exception as e:
        print(f"[BRENT] Yahoo inválido: {e}")
        return []

def _serie_brent_csv():
    """Série diária do Brent via GitHub Datasets (reserva; pode atrasar vários dias)."""
    content = fetch_url("https://raw.githubusercontent.com/datasets/oil-prices/main/data/brent-daily.csv")
    if not content:
        return []
    out = []
    for l in content.strip().split('\n'):
        p = l.strip().split(',')
        if len(p) >= 2 and re.match(r'\d{4}-\d{2}-\d{2}$', p[0]):
            try:
                out.append((p[0], round(float(p[1]), 2)))
            except ValueError:
                pass
    return out

def _data_br(iso):
    try:
        return datetime.strptime(iso, '%Y-%m-%d').strftime('%d/%m/%Y')
    except Exception:
        return iso

def get_brent(existing):
    """Brent: fonte principal Yahoo Finance (ICE, atualiza diariamente); reserva GitHub Datasets.
    Nunca troca um dado mais novo por um mais antigo."""
    print("[BRENT] Buscando dados...")
    serie = _serie_brent_yahoo("5d")
    fonte = "Yahoo Finance (ICE Brent)"
    if len(serie) < 2:
        serie = _serie_brent_csv()[-5:]
        fonte = "GitHub Datasets"
    atual = existing.get('brent') or {"valor": 0, "variacao": 0, "data": "—"}
    if len(serie) < 2:
        print("[BRENT] Falhou — mantendo último valor")
        return atual
    cur, prv = serie[-1][1], serie[-2][1]
    resultado = {"valor": cur, "variacao": round((cur - prv) / prv * 100, 2),
                 "data": _data_br(serie[-1][0]), "fonte": fonte}
    d_novo = _parse_data_br(resultado["data"])
    d_old = _parse_data_br(atual.get("data", ""))
    if d_novo and d_old and d_old > d_novo:
        print("[BRENT] Dado existente é mais recente — mantido")
        return atual
    print(f"[BRENT] USD {cur:.2f} ({resultado['variacao']:+.2f}%) — {resultado['data']} [{fonte}]")
    return resultado

def get_historico_brent(existing):
    """Últimas 8 semanas do Brent (1 ponto por semana, terminando no dado mais recente)."""
    print("[BRENT HIST] Atualizando histórico...")
    serie = _serie_brent_yahoo("3mo")
    if len(serie) < 20:
        serie = _serie_brent_csv()
    if len(serie) < 20:
        return existing.get('historico_brent', [])
    pontos = list(reversed(serie[::-1][::5][:8]))
    result = []
    for iso, v in pontos:
        try:
            data = datetime.strptime(iso, '%Y-%m-%d').strftime('%d/%m')
        except Exception:
            data = iso[5:]
        result.append({"data": data, "valor": v})
    print(f"[BRENT HIST] {len(result)} pontos")
    return result

CAPITAIS_UF = [
    ("AC", "Acre", "rio-branco-ac"), ("AL", "Alagoas", "maceio-al"),
    ("AP", "Amapá", "macapa-ap"), ("AM", "Amazonas", "manaus-am"),
    ("BA", "Bahia", "salvador-ba"), ("CE", "Ceará", "fortaleza-ce"),
    ("DF", "Distrito Federal", "brasilia-df"), ("ES", "Espírito Santo", "vitoria-es"),
    ("GO", "Goiás", "goiania-go"), ("MA", "Maranhão", "sao-luis-ma"),
    ("MT", "Mato Grosso", "cuiaba-mt"), ("MS", "Mato Grosso do Sul", "campo-grande-ms"),
    ("MG", "Minas Gerais", "belo-horizonte-mg"), ("PA", "Pará", "belem-pa"),
    ("PB", "Paraíba", "joao-pessoa-pb"), ("PR", "Paraná", "curitiba-pr"),
    ("PE", "Pernambuco", "recife-pe"), ("PI", "Piauí", "teresina-pi"),
    ("RJ", "Rio de Janeiro", "rio-de-janeiro-rj"), ("RN", "Rio Grande do Norte", "natal-rn"),
    ("RS", "Rio Grande do Sul", "porto-alegre-rs"), ("RO", "Rondônia", "porto-velho-ro"),
    ("RR", "Roraima", "boa-vista-rr"), ("SC", "Santa Catarina", "florianopolis-sc"),
    ("SP", "São Paulo", "sao-paulo-sp"), ("SE", "Sergipe", "aracaju-se"),
    ("TO", "Tocantins", "palmas-to"),
]

ANP_CAPITAL = {'AC':'Rio Branco','AL':'Maceió','AP':'Macapá','AM':'Manaus','BA':'Salvador','CE':'Fortaleza',
    'DF':'Brasília','ES':'Vitória','GO':'Goiânia','MA':'São Luís','MT':'Cuiabá','MS':'Campo Grande',
    'MG':'Belo Horizonte','PA':'Belém','PB':'João Pessoa','PR':'Curitiba','PE':'Recife','PI':'Teresina',
    'RJ':'Rio de Janeiro','RN':'Natal','RS':'Porto Alegre','RO':'Porto Velho','RR':'Boa Vista',
    'SC':'Florianópolis','SP':'São Paulo','SE':'Aracaju','TO':'Palmas'}

def _capitais_sem_preco_anp(texto):
    """Dado o texto da Síntese Semanal da ANP, devolve as UFs cuja capital aparece sem preço ('-')
    em gasolina comum ou etanol (as colunas que entram na paridade). O pdf extrai as linhas fora de
    ordem (valores repetidos em formato 'R$'), então olhamos as 3 primeiras ocorrências da capital."""
    sem = set()
    norm = _normalizar(texto).splitlines()
    for uf, cap in ANP_CAPITAL.items():
        alvo = _normalizar(cap)
        vistas = 0
        for i, linha in enumerate(norm):
            l = linha.strip()
            if l.startswith(alvo):
                resto = l[len(alvo):].split()
                if not resto:  # nome sozinho na linha: valor na linha seguinte
                    prox = next((x.strip() for x in norm[i+1:i+4] if x.strip()), '')
                    resto = prox.split()
                if resto and resto[0] in ('-', '–', '—'):
                    sem.add(uf)
                    break
                vistas += 1
                if vistas >= 3:
                    break
    return sem

DIAG_PLN = {}
DIAG_ANP = {}
ANP_INFO = {}   # edição lida, período e capitais sem preço (persistido no JSON como anp_ultima)

ANP_BASES = [
    # Desde a ed. 49 (dez/2026) o gov.br publica em "arquivos-precos/"; a pasta antiga "precos/" fica como reserva.
    "https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/arquivos-precos/arq-sintese-semanal/2026/",
    "https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos/arq-sintese-semanal/2026/",
]

def _anp_nomes(ed):
    """A ANP não é consistente no nome do arquivo (sintese-precos-45.pdf, sinteseprecos20.pdf,
    sintese-precos-n46.pdf...). Tentamos as variantes conhecidas."""
    nomes = [f"sintese-precos-{ed}.pdf", f"sinteseprecos{ed}.pdf", f"sintese-precos-{ed:02d}.pdf",
             f"sinteseprecos{ed:02d}.pdf", f"sintese-precos-n{ed}.pdf", f"sintese-precos-n{ed:02d}.pdf"]
    return list(dict.fromkeys(nomes))

def get_capitais_sem_preco_anp(existing=None):
    """Baixa a edição mais recente da Síntese Semanal de Preços da ANP e identifica capitais sem preço
    na semana (ex.: Macapá '-'), para não misturar valores antigos de terceiros com a semana atual.
    Plano B em camadas: (1) variantes do nome do arquivo, 4 edições para trás; (2) se nada for lido,
    reaproveita o último resultado bom (até 21 dias); (3) senão, não exclui nada (falha segura).
    O estado fica em ANP_INFO e é gravado no JSON (anp_ultima) para o monitoramento."""
    import subprocess, tempfile, os
    try:
        # Edição 41 = semana encerrada em 10/10/2026; uma por semana.
        ed_max = 41 + (datetime.now().date() - datetime(2026, 10, 10).date()).days // 7
        for ed in range(ed_max, ed_max - 4, -1):
            dados = None
            for base, nome in [(b, n) for b in ANP_BASES for n in _anp_nomes(ed)]:
                try:
                    req = urllib.request.Request(base + nome, headers={'User-Agent': 'Mozilla/5.0 (compatible; RVBioenergia/1.0)'})
                    cand = urllib.request.urlopen(req, timeout=30).read()
                except Exception as e:
                    DIAG_ANP[f'ed{ed}'] = f'download falhou ({nome}): {str(e)[:60]}'
                    import time; time.sleep(1)
                    continue
                if cand.startswith(b'%PDF'):
                    dados = cand
                    DIAG_ANP[f'ed{ed}_arquivo'] = nome
                    break
                DIAG_ANP[f'ed{ed}'] = f'resposta não é PDF ({nome})'
            if dados is None:
                continue
            with tempfile.TemporaryDirectory() as tmp:
                pdf = os.path.join(tmp, 's.pdf')
                open(pdf, 'wb').write(dados)
                try:
                    txt = subprocess.run(['pdftotext', '-layout', pdf, '-'], capture_output=True, text=True, timeout=60).stdout
                except FileNotFoundError:
                    try:
                        import pypdf
                    except ImportError:
                        subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'pypdf'], timeout=120)
                        import pypdf
                    txt = '\n'.join((p.extract_text() or '') for p in pypdf.PdfReader(pdf).pages)
            sem = _capitais_sem_preco_anp(txt)
            periodo = 'não encontrado'
            try:
                per = re.search(r'(\d{2}/\d{2}/\d{4})\s*(?:a|à|-|–)\s*(\d{2}/\d{2}/\d{4})', txt)
                if per:
                    periodo = per.group(0)
                DIAG_ANP['periodo'] = periodo
                linhas_txt = [l.strip() for l in txt.splitlines()]
                for cap in ('São Paulo','Belo Horizonte','Rio de Janeiro','Curitiba','Porto Alegre','Salvador','Goiânia','Brasília','Florianópolis','Recife'):
                    DIAG_ANP['linhas_'+cap] = [l[:90] for l in linhas_txt if l.startswith(cap)][:4]
            except Exception as e:
                DIAG_ANP['erro_linhas'] = str(e)[:80]
            DIAG_ANP[f'ed{ed}'] = f'ok, {len(txt)} chars; sem preço: {sorted(sem)}; trecho Macapá: ' + ' | '.join(l.strip()[:60] for l in txt.splitlines() if 'Macap' in l)[:200]
            ANP_INFO.update({"edicao": ed, "periodo": periodo, "sem_preco": sorted(sem), "lido_em": datetime.now().isoformat()})
            print(f"[ANP] Edição {ed} ({periodo}): capitais sem preço na semana: {sorted(sem) or 'nenhuma'}")
            return sem
        DIAG_ANP['aviso'] = f'nenhuma das edições {ed_max}..{ed_max-3} pôde ser lida'
    except Exception as e:
        DIAG_ANP['erro'] = str(e)[:120]
        print(f"[ANP] Verificação indisponível: {e}")
    # Plano B: último resultado bom (até 21 dias)
    ult = (existing or {}).get('anp_ultima')
    try:
        if ult and (datetime.now() - datetime.fromisoformat(ult['lido_em'])).days <= 21:
            ANP_INFO.update(ult)
            DIAG_ANP['plano_b'] = f"reaproveitado resultado da edição {ult.get('edicao')} ({ult.get('periodo')})"
            print(f"[ANP] Plano B: reaproveitando edição {ult.get('edicao')}")
            return set(ult.get('sem_preco', []))
    except Exception:
        pass
    return set()

def get_pln_diario(existing):
    """Indicador diário do etanol hidratado CEPEA/ESALQ/B3 posto Paulínia (R$/m³ -> R$/L).
    Tenta a página do CEPEA; falha segura: mantém o dado anterior e registra o motivo em DIAG_PLN."""
    url = "https://www.cepea.org.br/br/indicador/etanol-diario-paulinia.aspx"
    html = fetch_url(url, timeout=25)
    if not html:
        DIAG_PLN['status'] = 'cepea inacessível'
        return existing.get('pln_diario')
    txt = re.sub(r'<[^>]+>', ' ', html)
    txt = re.sub(r'\s+', ' ', txt)
    linhas = re.findall(r'(\d{2}/\d{2}/\d{4})\s+(\d\.\d{3},\d{2})\s+(-?\d+,\d+)\s*%', txt)
    if len(linhas) < 2:
        DIAG_PLN['status'] = 'tabela não encontrada'
        DIAG_PLN['trecho'] = txt[:200]
        return existing.get('pln_diario')
    num = lambda v: float(v.replace('.', '').replace(',', '.'))
    d0, v0, var0 = linhas[0]
    v1 = num(linhas[1][1])
    DIAG_PLN['status'] = 'ok'
    return {
        'data': d0,
        'valor_m3': num(v0),
        'valor_litro': round(num(v0) / 1000, 4),
        'anterior_litro': round(v1 / 1000, 4),
        'variacao_dia': num(var0),
        'historico': [{'data': d, 'valor_litro': round(num(v) / 1000, 4)} for d, v, _ in linhas[:10]][::-1],
        'fonte': 'CEPEA/ESALQ/B3 — Indicador diário do etanol hidratado, posto Paulínia (SP)',
    }

def _coleta_numerando(slug):
    """Plano B para a ANP: o Numerando informa a data da última coleta da ANP por cidade.
    Retorna a data (date) ou None se a página não puder ser lida."""
    txt = fetch_url(f"https://numerando.com.br/combustiveis/cidade/{slug}", timeout=15)
    if not txt:
        return None
    m = re.search(r'[úu]ltima coleta em\s*(\d{2}/\d{2}/\d{4})', txt)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), '%d/%m/%Y').date()
    except Exception:
        return None

UNICA_FILE = 'unicadata.json'
UNICA_MAX_DIAS = 16   # semana da UNICAdata aceita até 16 dias após o fim (publicação semanal + folga)

def get_paridade_unicadata():
    """Paridade por estado da UNICAdata (Observatório da Cana, base ANP), semana fechada.
    O arquivo unicadata.json é atualizado toda semana pela RV (leitura do painel Power BI da
    UNICAdata). Se estiver ausente, incompleto ou velho, devolve None e o robô usa as capitais."""
    try:
        with open(UNICA_FILE, encoding='utf-8') as f:
            u = json.load(f)
        fim = datetime.strptime(u['semana_fim'], '%Y-%m-%d').date()
        ini = datetime.strptime(u['semana_inicio'], '%Y-%m-%d').date()
        idade = (datetime.now().date() - fim).days
        est = [e for e in u.get('estados', []) if e.get('etanol') and e.get('gasolina')]
        if idade > UNICA_MAX_DIAS or len(est) < 20:
            print(f"[PARIDADE UNICA] Arquivo com {len(est)} estados e semana de {idade} dias — usando capitais")
            return None
        n = u['nacional']
        periodo = f"{ini:%d/%m} a {fim:%d/%m/%Y}"
        nacional = {
            "paridade": n['paridade'],
            "etanol_medio": n['etanol'],
            "gasolina_media": n['gasolina'],
            "municipios_vantajosos": sum(1 for e in est if (e.get('paridade') or e['etanol'] / e['gasolina'] * 100) <= 70),
            "municipios_pesquisados": len(est),
            "base": "estados",
            "fonte": f"UNICAdata (base ANP) · média semanal por estado · {periodo}",
            "fonte_en": f"UNICAdata (ANP data) · weekly state average · {ini:%m/%d} to {fim:%m/%d/%Y}",
            "semana_ref": periodo,
        }
        estados = [{"uf": e['uf'], "nome": e['nome'], "etanol": e['etanol'], "gasolina": e['gasolina'],
                    "paridade": e.get('paridade')} for e in est]
        print(f"[PARIDADE UNICA] {len(estados)} estados, semana {periodo} | Paridade nacional: {n['paridade']}%")
        return nacional, estados
    except FileNotFoundError:
        print("[PARIDADE UNICA] unicadata.json não encontrado — usando capitais")
    except Exception as e:
        print(f"[PARIDADE UNICA] Erro ao ler unicadata.json: {e} — usando capitais")
    return None

def get_paridade_capitais(existing):
    """Busca preço de etanol/gasolina e paridade nas 27 capitais das UFs.
    Fonte: CombustívelBR (combustivelbr.com.br), que processa e publica os dados
    oficiais da pesquisa semanal da ANP por município — usamos apenas as capitais,
    não a base completa de +2.700 municípios."""
    print("[PARIDADE CAPITAIS] Buscando dados por capital (ANP via CombustívelBR)...")

    padrao_gas = re.compile(r'gasolina a R\$(\d+,\d+)/litro')
    padrao_eth = re.compile(r'etanol est[áa] a R\$(\d+,\d+)/litro')
    padrao_prop = re.compile(r'propor[çc][ãa]o é (\d+)%')

    estados = []
    falhas = 0
    sem_preco = get_capitais_sem_preco_anp(existing)
    for uf, nome, slug in CAPITAIS_UF:
        if uf in sem_preco:
            print(f"[PARIDADE CAPITAIS] {nome}: sem preço na ANP nesta semana — excluída")
            continue
        # Plano B (ANP inacessível pelo robô): descarta capital cuja última coleta tem mais de 14 dias
        col = _coleta_numerando(slug)
        DIAG_ANP.setdefault('coleta_capitais', {})[uf] = col.strftime('%d/%m/%Y') if col else 'n/d'
        if col and (datetime.now().date() - col).days > 14:
            print(f"[PARIDADE CAPITAIS] {nome}: última coleta ANP em {col:%d/%m/%Y} (>14 dias) — excluída")
            continue
        url = f"https://combustivelbr.com.br/cidade/{slug}"
        content = fetch_url(url, timeout=15)
        if not content:
            falhas += 1
            continue
        gas = padrao_gas.search(content)
        eth = padrao_eth.search(content)
        if not gas or not eth:
            falhas += 1
            continue
        gasolina = round(float(gas.group(1).replace(',', '.')), 2)
        etanol = round(float(eth.group(1).replace(',', '.')), 2)
        estados.append({"uf": uf, "nome": nome, "etanol": etanol, "gasolina": gasolina})

    if len(estados) < 20:
        print(f"[PARIDADE CAPITAIS] Falhou em {falhas}/27 — mantendo dados anteriores")
        return existing.get('nacional', {
            "paridade": 70.0, "etanol_medio": 4.80, "gasolina_media": 6.83,
            "municipios_vantajosos": 0, "municipios_pesquisados": 27
        }), existing.get('estados', [])

    etanol_medio = round(sum(e["etanol"] for e in estados) / len(estados), 2)
    gasolina_media = round(sum(e["gasolina"] for e in estados) / len(estados), 2)
    paridade = round(etanol_medio / gasolina_media * 100, 1)
    vantajosos = sum(1 for e in estados if e["etanol"] / e["gasolina"] * 100 <= 70)

    nacional = {
        "paridade": paridade,
        "etanol_medio": etanol_medio,
        "gasolina_media": gasolina_media,
        "municipios_vantajosos": vantajosos,
        "municipios_pesquisados": len(estados),
        "base": "capitais",
        "fonte": "ANP · preços médios semanais nas capitais",
        "fonte_en": "ANP · weekly average prices in state capitals",
    }
    print(f"[PARIDADE CAPITAIS] {len(estados)}/27 capitais coletadas ({falhas} falhas) | Paridade nacional: {paridade}%")
    return nacional, estados

def get_etanol_cepea(existing):
    """Busca os indicadores semanais do etanol hidratado e anidro CEPEA/ESALQ (SP).
    O site oficial cepea.org.br bloqueia scraping automatizado, então usamos o
    espelho público do Notícias Agrícolas, que replica a mesma tabela do CEPEA/ESALQ
    (Fonte: Cepea/Esalq) sem bloqueio."""
    # 1) Fonte oficial: página de indicadores do CEPEA (abre no servidor do GitHub; o espelho do
    #    Notícias Agrícolas passou a responder 403 e deixou o etanol semanal parado).
    def parse_cepea_oficial():
        html = fetch_url("https://www.cepea.org.br/br/indicador/etanol.aspx", timeout=30)
        if not html:
            return None, None
        txt = re.sub(r'<[^>]+>', '|', html)
        txt = re.sub(r'\s+', ' ', txt)
        txt = re.sub(r'\|(\s*\|)+', '|', txt)
        linha = re.compile(r'\d{2}\s*-\s*(\d{2}/\d{2}/\d{4})\|(\d+,\d+)\|\d+,\d+\|(-?\d+,\d+)%')
        def bloco(titulo, fim):
            i = txt.find(titulo)
            if i < 0:
                return None
            j = txt.find(fim, i + len(titulo)) if fim else -1
            trecho = txt[i:j] if j > 0 else txt[i:i + 4000]
            res = [{"data": d, "valor": round(float(v.replace(',', '.')), 4),
                    "variacao": round(float(var.replace(',', '.')), 2)} for d, v, var in linha.findall(trecho)]
            return res or None
        hid_ = bloco('INDICADOR SEMANAL DO ETANOL HIDRATADO', 'INDICADOR SEMANAL DO ETANOL ANIDRO')
        ani_ = bloco('INDICADOR SEMANAL DO ETANOL ANIDRO', None)
        return hid_, ani_

    hid, ani = parse_cepea_oficial()
    if hid and ani:
        print("[ETANOL CEPEA] Fonte oficial cepea.org.br OK")
        etanol = {
            "hidratado": hid[0]["valor"],
            "hidratado_anterior": hid[1]["valor"] if len(hid) > 1 else hid[0]["valor"],
            "anidro": ani[0]["valor"],
            "anidro_anterior": ani[1]["valor"] if len(ani) > 1 else ani[0]["valor"],
            "semana_fim": hid[0]["data"],
        }
        historico = [{"data": h["data"][:5], "valor": h["valor"]} for h in reversed(hid[:5])]
        print(f"[ETANOL CEPEA] Hidratado R$ {etanol['hidratado']} ({hid[0]['variacao']:+.2f}%) | Anidro R$ {etanol['anidro']} ({ani[0]['variacao']:+.2f}%) | semana até {hid[0]['data']}")
        return etanol, historico

    print("[ETANOL CEPEA] Fonte oficial indisponível — tentando espelho Notícias Agrícolas...")

    padrao = re.compile(
        r'\d{2}\s*-\s*(\d{2}/\d{2}/\d{4})[^0-9]{1,300}?(\d+,\d+)[^0-9+\-]{1,60}?([+\-]?\d+,\d+)',
        re.DOTALL
    )

    def parse_indicador(url):
        content = fetch_url(url, timeout=15)
        if not content:
            return None
        resultados = []
        for data_str, valor_str, var_str in padrao.findall(content):
            try:
                resultados.append({
                    "data": data_str,
                    "valor": round(float(valor_str.replace(',', '.')), 4),
                    "variacao": round(float(var_str.replace(',', '.')), 2)
                })
            except ValueError:
                continue
        return resultados or None

    hid = parse_indicador("https://www.noticiasagricolas.com.br/cotacoes/sucroenergetico/indicador-semanal-etanol-hidratado-cepea-esalq")
    ani = parse_indicador("https://www.noticiasagricolas.com.br/cotacoes/sucroenergetico/indicador-semanal-etanol-anidro-cepea-esalq")

    if not hid or not ani:
        print("[ETANOL CEPEA] Falhou — mantendo últimos valores")
        etanol = existing.get('etanol_paulinia', {
            "hidratado": 2.2618, "hidratado_anterior": 2.2429,
            "anidro": 2.5509, "anidro_anterior": 2.5311
        })
        return etanol, existing.get('historico_hidratado', [])

    etanol = {
        "hidratado": hid[0]["valor"],
        "hidratado_anterior": hid[1]["valor"] if len(hid) > 1 else hid[0]["valor"],
        "anidro": ani[0]["valor"],
        "anidro_anterior": ani[1]["valor"] if len(ani) > 1 else ani[0]["valor"]
    }

    # Histórico: últimas 5 semanas, ordem cronológica (para o gráfico)
    ultimas5 = list(reversed(hid[:5]))
    historico = [{"data": h["data"][:5], "valor": h["valor"]} for h in ultimas5]

    print(f"[ETANOL CEPEA] Hidratado R$ {etanol['hidratado']} ({hid[0]['variacao']:+.2f}%) | Anidro R$ {etanol['anidro']} ({ani[0]['variacao']:+.2f}%)")
    return etanol, historico

def _normalizar(txt):
    """Remove acentos e coloca em minúsculas, para comparação de palavras-chave."""
    nfkd = unicodedata.normalize('NFKD', txt)
    return ''.join(c for c in nfkd if not unicodedata.combining(c)).lower()

# Só entram notícias que toquem diretamente a atuação da RV Bioenergia (trading de
# etanol/biodiesel). Notícias de soja, milho (fora do contexto de etanol), café, boi
# etc. — comuns em portais agrícolas genéricos — são descartadas mesmo vindo da
# mesma fonte, a menos que também citem um destes termos.
PALAVRAS_RELEVANTES = [
    "etanol", "biodiesel", "b100", "b-100", "diesel", "gasolina", "anp", "cepea",
    "esalq", "renovabio", "cbio", "cbios", "brent", "petroleo", "cana-de-acucar",
    "cana", "moagem", "safra de cana", "usina", "alcool combustivel", "icms",
    "pis/cofins", "cofins", "tributacao de combustiveis", "aliquota", "subvencao",
    "plp dos combustiveis", "combustivel", "combustiveis", "biocombustivel",
    "biocombustiveis", "sucroenergetico", "hidratado", "anidro", "paridade",
    "usinas sucroalcooleiras",
]

PALAVRAS_EXCLUIR = [
    "trabalhador", "resgatad", "escravo", "tst ", "acidente", "demiss", "greve",
    "hibrido", "eletric", "futebol", "eleicao", "candidato",
    # fora do segmento (entram por citar Cepea/usina/etc.)
    " ovo", "ovos ", "leite", "frango", "suino", "bovino", "boi gordo", "cafe ", "laranja", "tilapia",
    "solar", "solares", "fotovolt", "eolic", "hidreletric",
]

def _relevante(titulo):
    t = _normalizar(titulo)
    if any(x in t for x in PALAVRAS_EXCLUIR):
        return False
    return any(p in t for p in PALAVRAS_RELEVANTES)

def _traduzir_en(texto):
    """Traduz um título de notícia para inglês via API pública MyMemory (gratuita,
    sem necessidade de chave). Se a tradução falhar por qualquer motivo (rede,
    limite de uso, resposta inválida), devolve o texto original em português —
    nunca deixa o pipeline quebrar por causa da tradução."""
    try:
        q = urllib.parse.quote(texto)
        url = f"https://api.mymemory.translated.net/get?q={q}&langpair=pt|en"
        content = fetch_url(url, timeout=10)
        if not content:
            return texto
        data = json.loads(content)
        traduzido = data.get('responseData', {}).get('translatedText')
        if traduzido and len(traduzido.strip()) > 3 and "MYMEMORY WARNING" not in traduzido.upper():
            return traduzido.strip()
        return texto
    except Exception:
        return texto

JANELA_UNICA = 21

def get_noticias(existing):
    """Busca notícias do setor via RSS público e mantém uma janela rolante de 7 dias:
    notícias novas são adicionadas às existentes (sem apagar o que ainda é válido),
    duplicatas são removidas e o que passou de 7 dias é descartado automaticamente.
    Filtro de relevância: só entra notícia sobre etanol/biodiesel/diesel/gasolina,
    ANP/CEPEA/ESALQ, RenovaBio/CBios, Brent/petróleo, cana-de-açúcar/safra/usina ou
    tributação de combustíveis — descarta ruído de portais agrícolas genéricos.
    Não depende de IA — é uma lógica de palavras-chave + data + deduplicação,
    mais previsível e barata."""
    print("[NOTICIAS] Buscando via RSS...")
    import html as _html, email.utils as _eu
    # Fontes que respondem no servidor do GitHub (testadas em 23/11/2026). Notícias Agrícolas (404) e
    # UDOP (feed sem itens) foram removidas; NovaCana sozinha tomava todas as 10 vagas.
    # 16/12/2026 (regra do Ricardo): a UNICA é a referência principal de notícias e decisões do setor;
    # as demais fontes são secundárias. A UNICA publica pouco (≈1/semana), por isso fica 21 dias no painel
    # e sempre à frente das demais.
    feeds = [
        ("https://unica.com.br/noticias/feed/", "UNICA", "Etanol"),
        ("https://www.novacana.com/feed", "NovaCana", "Etanol"),
        ("https://www.biodieselbr.com/rss.xml", "BiodieselBR", "Biocombustíveis"),
        ("https://eixos.com.br/feed/", "Eixos", "Energia"),
        ("https://jornalcana.com.br/feed/", "JornalCana", "Produção"),
        ("https://www.petronoticias.com.br/feed", "Petronotícias", "Brent"),
        ("https://www.canalrural.com.br/feed/", "Canal Rural", "Etanol"),
    ]
    novas = []
    descartadas = 0
    agora = datetime.now()
    for url, fonte, tag_padrao in feeds:
        content = fetch_url(url, timeout=15)
        if not content:
            continue
        for item in re.findall(r'<item[ >].*?</item>', content, re.DOTALL)[:15]:
            mt = re.search(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>', item, re.DOTALL)
            ml = re.search(r'<link>(?:<!\[CDATA\[)?\s*(https?://[^<\]\s]+)', item)
            if not mt:
                continue
            title = _html.unescape(re.sub(r'\s+', ' ', mt.group(1))).strip()
            if title.isupper():
                peq = {'de','da','do','das','dos','e','em','no','na','nos','nas','por','para','com','a','o','as','os','ao','mas','que'}
                title = ' '.join(w.lower() if (i and w.lower() in peq) else w.capitalize() for i, w in enumerate(title.split()))
            if len(title) < 10:
                continue
            if fonte != "UNICA" and not _relevante(title):
                descartadas += 1
                continue
            # Data real de publicação (pubDate); sem ela, usa hoje
            data_pub = agora
            mp = re.search(r'<pubDate>(.*?)</pubDate>', item)
            if mp:
                try:
                    data_pub = _eu.parsedate_to_datetime(mp.group(1).strip()).replace(tzinfo=None)
                except Exception:
                    pass
            if data_pub < agora - timedelta(days=JANELA_UNICA if fonte == "UNICA" else 7):
                continue
            tag = "Etanol" if "etanol" in title.lower() else \
                  "Brent" if any(w in title.lower() for w in ["brent","petróleo","petroleo","crude"]) else \
                  "Produção" if any(w in title.lower() for w in ["safra","moagem","produção","usina"]) else \
                  "ANP" if "anp" in title.lower() else \
                  "RenovaBio" if any(w in title.lower() for w in ["cbio","renovabio","carbono"]) else \
                  tag_padrao
            novas.append({
                "titulo": title[:120],
                "fonte": fonte,
                "url": ml.group(1) if ml else "#",
                "tag": tag,
                "data": data_pub.strftime("%d/%m/%Y")
            })

    # UNICA também chega pelo unicadata.json (o site da UNICA recusa o robô do GitHub; a leitura
    # semanal pelo Chrome grava as notícias lá)
    try:
        with open(UNICA_FILE, encoding='utf-8') as f:
            for n in json.load(f).get('noticias', []):
                dt = datetime.strptime(n['data'], '%Y-%m-%d')
                if dt >= agora - timedelta(days=JANELA_UNICA):
                    novas.append({"titulo": n['titulo'][:120], "fonte": "UNICA", "url": n.get('url') or '#',
                                  "tag": "Etanol" if 'etanol' in n['titulo'].lower() else "Produção",
                                  "data": dt.strftime("%d/%m/%Y")})
    except Exception as e:
        print(f"[NOTICIAS] UNICA via unicadata.json indisponível: {e}")

    if not novas:
        print("[NOTICIAS] RSS falhou ou nada relevante nesta rodada — mantendo janela de 7 dias já existente")
    print(f"[NOTICIAS] {descartadas} descartadas por não serem relevantes ao segmento")

    # Junta existentes + novas, deduplicando por URL (fallback: título) e mantendo a data mais antiga
    # de cada notícia (para a janela de 7 dias contar a partir da primeira vez que ela apareceu).
    combinadas = {}
    for n in [x for x in existing.get('noticias', []) if x.get('fonte') == 'UNICA' or _relevante(x.get('titulo',''))] + novas:
        chave = n.get('url') if n.get('url') and n['url'] != '#' else n.get('titulo', '').lower()
        if not chave:
            continue
        if chave not in combinadas:
            combinadas[chave] = n
        else:
            # Mantém a versão com a data mais antiga (primeira coleta), mas atualiza tag/fonte se vier melhor
            existente_dt = _parse_data_br(combinadas[chave]['data'])
            nova_dt = _parse_data_br(n['data'])
            if existente_dt and nova_dt and nova_dt < existente_dt:
                combinadas[chave]['data'] = n['data']

    # Filtra: só mantém notícias com até 7 dias
    limite = datetime.now() - timedelta(days=7)
    validas = []
    for n in combinadas.values():
        dt = _parse_data_br(n['data'])
        lim = datetime.now() - timedelta(days=JANELA_UNICA) if n.get('fonte') == 'UNICA' else limite
        if dt is None or dt >= lim:
            validas.append(n)

    # Traduz para inglês só as notícias que ainda não têm tradução salva
    # (as que já estão na janela de 7 dias mantêm a tradução feita anteriormente)
    traduzidas = 0
    for n in validas:
        if not n.get('titulo_en'):
            n['titulo_en'] = _traduzir_en(n['titulo'])
            traduzidas += 1
    if traduzidas:
        print(f"[NOTICIAS] {traduzidas} título(s) traduzido(s) para inglês")

    # Ordena da mais recente para a mais antiga, limita a 10 para não sobrecarregar o painel
    validas.sort(key=lambda n: _parse_data_br(n['data']) or datetime.min, reverse=True)
    # Diversidade: revezamento entre as fontes (a mais recente de cada uma por rodada),
    # para nenhuma fonte ocupar o painel inteiro.
    por_fonte = {}
    for n in validas:
        por_fonte.setdefault(n.get('fonte', '?'), []).append(n)
    resultado = por_fonte.pop('UNICA', [])[:3]   # UNICA primeiro (referência principal), até 3
    while len(resultado) < 10 and any(por_fonte.values()):
        for f in list(por_fonte):
            if por_fonte[f] and len(resultado) < 10:
                resultado.append(por_fonte[f].pop(0))
    resultado.sort(key=lambda n: (n.get('fonte') == 'UNICA', _parse_data_br(n['data']) or datetime.min), reverse=True)

    print(f"[NOTICIAS] {len(novas)} relevantes coletadas | {len(resultado)} válidas na janela de 7 dias")
    return resultado

def _parse_data_br(data_str):
    """Converte 'DD/MM/YYYY' em datetime; retorna None se inválido."""
    try:
        return datetime.strptime(data_str, "%d/%m/%Y")
    except (ValueError, TypeError):
        return None

def semana_atual():
    hoje = datetime.now()
    inicio = hoje - timedelta(days=hoje.weekday())
    fim = inicio + timedelta(days=6)
    return f"{inicio.strftime('%d/%m')} – {fim.strftime('%d/%m/%Y')}"

def main():
    print("=" * 50)
    print("RV Bioenergia — Coletor de Dados")
    print(f"Executando: {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    print("=" * 50)

    # Carrega dados existentes como fallback
    existing = load_existing()
    print(f"[INFO] Dados existentes carregados: {existing.get('atualizado','—')}")

    # Brent: 100% automático
    brent = get_brent(existing)
    hist_brent = get_historico_brent(existing)

    # Etanol CEPEA/ESALQ: automático via espelho Notícias Agrícolas
    etanol, hist_eth = get_etanol_cepea(existing)

    # Paridade e preços por estado: UNICAdata (estados) com reserva nas capitais (ANP/CombustívelBR)
    pln_diario = get_pln_diario(existing)
    # Desde 16/12/2026 a referência é a UNICAdata (média semanal por estado, base ANP);
    # as capitais (CombustívelBR) ficam como reserva se o arquivo da UNICAdata estiver velho.
    _u = get_paridade_unicadata()
    if _u:
        nacional, estados = _u
        get_capitais_sem_preco_anp(existing)   # mantém anp_ultima/diagnóstico da Síntese da ANP
    else:
        nacional, estados = get_paridade_capitais(existing)

    # Notícias: RSS automático com fallback
    noticias = get_noticias(existing)

    dados = {
        "atualizado": datetime.now().isoformat(),
        "semana": semana_atual(),
        "nacional": nacional,
        "brent": brent,
        "etanol_paulinia": etanol,
        "historico_hidratado": hist_eth,
        "historico_brent": hist_brent,
        "estados": estados,
        "pln_diario": pln_diario,
        "anp_ultima": ANP_INFO or existing.get('anp_ultima'),
        "diagnostico_anp": DIAG_ANP,
        "diagnostico_pln": DIAG_PLN,
        "noticias": noticias
    }

    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)

    print(f"\n✓ {OUTPUT_FILE} atualizado")
    print(f"  Brent: USD {dados['brent']['valor']} ({dados['brent']['variacao']:+.2f}%)")
    print(f"  Etanol Hid.: R$ {dados['etanol_paulinia']['hidratado']}")
    print(f"  Paridade nacional: {dados['nacional']['paridade']}%")
    print(f"  Notícias: {len(dados['noticias'])}")

if __name__ == "__main__":
    main()
