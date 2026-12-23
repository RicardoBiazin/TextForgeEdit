"""Gravar o documento sem nunca te-lo inteiro na memoria.

Uma peca ORIGINAL vai do arquivo velho para o novo como BYTES: nao e'
decodificada, nao e' recodificada, nao vira `str`. So' o que o usuario digitou
passa por codificacao -- e ele ja' esta' em bytes desde que foi digitado.

O pico de memoria e' um bloco, e nao o arquivo. Gravar 240 MB com tres paragrafos
alterados custa 240 MB de DISCO e alguns MB de RAM.

A ORDEM NO WINDOWS NAO E' NEGOCIAVEL, e e' a razao de `antes_de_trocar` existir:

    escrever o temporario   <- com o mmap ABERTO: e' de onde vem cada peca
    fechar o mmap           <- um mmap vivo SEGURA o arquivo
    trocar                  <- ReplaceFileW / os.replace
    reabrir                 <- a `Original` nova, sobre o arquivo gravado

Fechar antes de escrever produz um arquivo vazio. Deixar aberto faz a troca
falhar com acesso negado. As duas falhas ja' aconteceram no projeto irmao.

A troca e' ATOMICA: enquanto o temporario esta' sendo escrito, o arquivo do
usuario continua intacto no lugar. Disco cheio, queda de energia ou cancelamento
no meio nao deixam o arquivo pela metade -- eles deixam o arquivo ORIGINAL.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import time

from tfedit.pecas import ORIGINAL, Documento
from tfedit import log_interno


log = log_interno.obter(__name__)

#: Quanto se copia por vez. O bastante para o custo por byte ser o do memcpy.
BLOCO = 4 * 1024 * 1024

#: Folga exigida alem do tamanho do arquivo, para o temporario caber com sobra.
FOLGA = 16 * 1024 * 1024

SUFIXO = ".tfenew"

#: Esperas entre tentativas de troca. Antivirus e indexador do Windows abrem o
#: arquivo por alguns milissegundos logo depois de ele ser escrito, e a troca
#: falha com "acesso negado" que some sozinho.
ESPERAS = (0.0, 0.05, 0.15, 0.40)


class SemEspaco(OSError):
    """Nao ha' espaco para o temporario da troca atomica."""


class FalhaNaTroca(OSError):
    """O temporario foi escrito, mas nao substituiu o destino."""

    #: True quando o temporario e' a unica copia inteira dos dados (a gravacao
    #: por dentro falhou no meio) e por isso NAO pode ser apagado.
    manter_temporario = False


def espaco_livre(caminho) -> int:
    """Bytes livres na unidade do arquivo. -1 quando nao da' para saber."""
    try:
        alvo = pathlib.Path(caminho)
        pasta = alvo.parent if alvo.parent.exists() else pathlib.Path(".")
        return shutil.disk_usage(pasta).free
    except OSError:
        return -1


def conferir_espaco(caminho, previsto: int) -> None:
    """Levanta `SemEspaco` ANTES de escrever o primeiro byte.

    O temporario nasce na MESMA PASTA do destino -- obrigatorio, porque
    `os.replace` entre volumes falha e e' comum o arquivo estar num mapeamento de
    rede com o %TEMP% em C:. Descobrir que faltou disco depois de escrever
    200 MB e' o pior momento possivel.
    """
    livre = espaco_livre(caminho)
    if livre < 0:
        return
    if livre < previsto + FOLGA:
        faltam = (previsto + FOLGA - livre) // (1024 * 1024)
        raise SemEspaco(
            f"Faltam cerca de {faltam} MB livres em "
            f"{pathlib.Path(caminho).drive or 'disco'}. A gravação "
            f"atômica escreve um arquivo temporário do mesmo tamanho "
            f"ao lado do original.")


def blocos(documento: Documento, cancelar=None):
    """Gera os bytes do arquivo novo, na ordem das pecas."""
    for peca in documento.blocos():
        if peca.tamanho <= 0:
            continue
        if peca.fonte == ORIGINAL:
            posicao = peca.inicio
            fim = peca.inicio + peca.tamanho
            while posicao < fim:
                if cancelar is not None and cancelar():
                    return
                ate = min(posicao + BLOCO, fim)
                yield documento.original.ler(posicao, ate)
                posicao = ate
        else:
            yield bytes(documento._adicionado[
                peca.inicio:peca.inicio + peca.tamanho])


def gravar(caminho, documento: Documento, *, antes_de_trocar=None,
           cancelar=None, produtor=None, previsto=None) -> int:
    """Grava o documento. Devolve quantos bytes foram escritos.

    `produtor` troca a fonte dos bytes -- e' assim que a conversao de
    codificacao (`conversao.py`) reaproveita a troca atomica, o retry e a
    conferencia de espaco sem duplicar nada. Ele recebe `(documento, cancelar)`
    e devolve um iterador de bytes.

    `previsto` e' o tamanho ESPERADO do resultado, para a conferencia de
    espaco. O padrao -- o tamanho do documento -- so' vale quando os bytes
    saem como entraram; convertendo para UTF-16 o arquivo dobra, e conferir
    pelo tamanho antigo deixaria o disco encher no meio da escrita.
    """
    alvo = pathlib.Path(caminho)
    conferir_espaco(alvo, documento.tamanho if previsto is None else previsto)
    temporario = alvo.with_name(alvo.name + SUFIXO)
    fonte = produtor if produtor is not None else blocos
    escritos = 0

    try:
        with open(temporario, "wb") as saida:
            for bloco in fonte(documento, cancelar):
                if bloco:
                    saida.write(bloco)
                    escritos += len(bloco)
            saida.flush()
            # fsync ANTES da troca: sem ele, um desligamento entre o write e o
            # replace pode deixar o temporario vazio E ja' trocado.
            os.fsync(saida.fileno())
    except BaseException:
        # Qualquer falha, inclusive cancelamento, deixa o ORIGINAL intacto --
        # nada foi trocado ainda. O temporario sai para nao deixar um arquivo
        # de 240 MB pela metade ao lado do bom.
        _remover(temporario)
        raise

    manter = False
    try:
        if antes_de_trocar is not None:
            antes_de_trocar()
        _trocar(temporario, alvo)
    except FalhaNaTroca as erro:
        manter = erro.manter_temporario
        raise
    finally:
        if not manter:
            _remover(temporario)
    log.info("gravado %s (%d bytes, %d peca(s))", alvo, escritos,
             len(documento.blocos()))
    return escritos


def gravar_bytes(caminho, dados: bytes) -> int:
    """Grava bytes prontos, com a MESMA troca atomica do resto.

    Existe para a planilha: um `.xlsx` nao passa por `Documento` -- nao tem
    linhas, nao tem fatia, e a gravacao dele e' um patch nos bytes do proprio
    pacote ZIP (ver `planilha/gravador.py`). O que ele precisa daqui e' o que
    vale de verdade nesta gravacao: conferir espaco ANTES do primeiro byte,
    escrever num temporario ao lado e trocar com `ReplaceFileW`, que preserva
    dono, ACLs e fluxos alternativos do arquivo original.

    Reescrever essa parte no modulo da planilha seria ter duas gravacoes
    atomicas para manter em dia -- e a segunda sempre atrasada.
    """
    alvo = pathlib.Path(caminho)
    conferir_espaco(alvo, len(dados))
    temporario = alvo.with_name(alvo.name + SUFIXO)
    try:
        with open(temporario, "wb") as saida:
            saida.write(dados)
            saida.flush()
            os.fsync(saida.fileno())
    except BaseException:
        _remover(temporario)
        raise

    try:
        _trocar(temporario, alvo)
    finally:
        _remover(temporario)
    log.info("gravado %s (%d bytes, conteudo pronto)", alvo, len(dados))
    return len(dados)


def _remover(caminho: pathlib.Path) -> None:
    if caminho.exists():
        try:
            caminho.unlink()
        except OSError:
            pass


def _trocar(temporario: pathlib.Path, destino: pathlib.Path) -> None:
    """Substitui o destino pelo temporario, com retry.

    `ReplaceFileW` e' preferido a `os.replace` no Windows: ele PRESERVA dono,
    ACLs, atributos e fluxos alternativos do arquivo original. O `os.replace`
    cria um arquivo novo com as permissoes herdadas da pasta -- num arquivo com
    ACE explicita, salvar mudaria quem pode le-lo.
    """
    ultimo: OSError | None = None
    for espera in ESPERAS:
        if espera:
            time.sleep(espera)
        try:
            if os.name == "nt" and _replace_file_w(temporario, destino):
                return
            os.replace(temporario, destino)
            return
        except OSError as exc:
            ultimo = exc
    donos = quem_segura(destino)
    if not donos and _gravar_no_lugar(temporario, destino):
        return
    if donos:
        lista = ", ".join(f"{nome} (PID {pid})" for pid, nome in donos)
        raise FalhaNaTroca(
            f"Não foi possível salvar {destino.name}: o arquivo está aberto "
            f"em outro processo: {lista}. Feche-o lá (ou use só uma "
            f"janela do TextForgeEdit) e salve de novo. "
            f"O arquivo original NÃO foi alterado.") from ultimo
    raise FalhaNaTroca(
        f"Não foi possível substituir {destino.name}: {ultimo}. "
        f"O arquivo original NÃO foi alterado.") from ultimo


def _gravar_no_lugar(temporario: pathlib.Path, destino: pathlib.Path) -> bool:
    """Ultimo recurso: sobrescreve o destino POR DENTRO, sem trocar o arquivo.

    A troca (`ReplaceFileW`/`os.replace`) exige permissao de APAGAR o destino.
    Um arquivo com ACL fechada so' para leitura e escrita -- caso comum de
    `.env` endurecido -- nao tem essa permissao, mas aceita escrita. Gravar por
    dentro preserva dono e ACL, que e' o que o arquivo pediu.

    Nao e' atomico, e por isso so' roda depois de a troca falhar e de ninguem
    mais segurar o arquivo. O temporario, completo e ja' no disco, so' sai
    depois: se a copia falhar no meio, ele fica ao lado como copia de
    seguranca, e o erro diz onde. Devolve False quando nao deu (sem escrita).
    """
    comecou = False
    try:
        tamanho = temporario.stat().st_size
        with open(temporario, "rb") as origem, open(destino, "r+b") as saida:
            while True:
                bloco = origem.read(BLOCO)
                if not bloco:
                    break
                comecou = True
                saida.write(bloco)
            saida.truncate(tamanho)
            saida.flush()
            os.fsync(saida.fileno())
    except OSError as exc:
        log.warning("gravacao no lugar de %s falhou: %s", destino, exc)
        if comecou:
            erro = FalhaNaTroca(
                f"A gravação de {destino.name} foi interrompida no meio ({exc}). "
                f"O texto completo está em {temporario}; copie-o por cima do "
                f"arquivo para recuperar.")
            erro.manter_temporario = True
            raise erro from exc
        return False
    log.warning("%s sem permissao de troca: gravado por dentro do arquivo",
                destino)
    return True


def quem_segura(caminho) -> list[tuple[int, str]]:
    """Processos (pid, nome) que seguram o arquivo, pelo Restart Manager.

    Um mmap vivo de OUTRO processo -- por exemplo uma segunda janela do
    editor com o mesmo arquivo -- faz a troca falhar com "acesso negado". O
    Restart Manager enxerga esse caso. O proprio processo fica fora da lista.
    Qualquer falha devolve lista vazia: e' so' para explicar o erro.
    """
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class _Processo(ctypes.Structure):
            _fields_ = [("pid", wintypes.DWORD),
                        ("inicio", wintypes.FILETIME)]

        class _Info(ctypes.Structure):
            _fields_ = [("processo", _Processo),
                        ("app", ctypes.c_wchar * 256),
                        ("servico", ctypes.c_wchar * 64),
                        ("tipo", ctypes.c_int),
                        ("estado", ctypes.c_ulong),
                        ("sessao", wintypes.DWORD),
                        ("reiniciavel", wintypes.BOOL)]

        rm = ctypes.WinDLL("Rstrtmgr", use_last_error=True)
        sessao = wintypes.DWORD()
        chave = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(sessao), 0, chave):
            return []
        try:
            arquivos = (wintypes.LPCWSTR * 1)(str(pathlib.Path(caminho).resolve()))
            if rm.RmRegisterResources(sessao, 1, arquivos, 0, None, 0, None):
                return []
            precisa = wintypes.UINT(0)
            quantos = wintypes.UINT(0)
            motivos = wintypes.DWORD(0)
            rm.RmGetList(sessao, ctypes.byref(precisa), ctypes.byref(quantos),
                         None, ctypes.byref(motivos))
            if precisa.value == 0:
                return []
            lista = (_Info * precisa.value)()
            quantos = wintypes.UINT(precisa.value)
            if rm.RmGetList(sessao, ctypes.byref(precisa),
                            ctypes.byref(quantos), lista,
                            ctypes.byref(motivos)):
                return []
            meu = os.getpid()
            return [(lista[i].processo.pid, lista[i].app)
                    for i in range(quantos.value)
                    if lista[i].processo.pid != meu]
        finally:
            rm.RmEndSession(sessao)
    except Exception:                          # noqa: BLE001 - so' explica
        return []


def _replace_file_w(temporario: pathlib.Path, destino: pathlib.Path) -> bool:
    """`ReplaceFileW` do Windows. False quando nao deu (quem chama tenta o resto)."""
    if not destino.exists():
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.ReplaceFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
            wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
        kernel32.ReplaceFileW.restype = wintypes.BOOL
        # 0x1 = REPLACEFILE_WRITE_THROUGH
        return bool(kernel32.ReplaceFileW(str(destino), str(temporario), None,
                                          0x1, None, None))
    except (OSError, AttributeError, ImportError):
        return False
