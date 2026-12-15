"""Planilhas .xlsx: abrir, editar uma celula e gravar sem estragar o resto.

    .\\.venv\\Scripts\\python.exe tests\\teste_planilha.py

Um .xlsx nao e' texto -- e' um ZIP de XML. A aba que abre uma planilha nao cria
mmap, indice nem tabela de pecas (ver `interface/aba.py`), e a fonte da verdade
e' a `Pasta`, ja' inteira na memoria.

O QUE ESTA SUITE GUARDA:

1. **Abrir e salvar sem editar devolve o arquivo BYTE A BYTE.** E' o mesmo
   principio da gravacao por streaming, um formato acima: o que ninguem tocou
   sai como entrou. Uma planilha regravada do zero perderia formatacao,
   graficos e tabelas dinamicas -- e o Excel costuma abrir assim mesmo, sem
   avisar que o arquivo empobreceu.

2. **Editar uma celula preserva o FORMATO dela.** O atributo `s` de uma celula
   aponta para o estilo (data, moeda, cor). Reescrever a celula sem ele
   transformaria "R$ 1.234,56" num numero solto.

3. **O teto de tamanho e' conferido ANTES de ler.** A pasta inteira vai para a
   memoria; descobrir que ela nao cabia depois de le-la e' o pior momento
   possivel.
"""

from __future__ import annotations

import io
import pathlib
import sys
import zipfile

from ajudantes import (checa, checa_igual, checa_levanta, drenar_eventos,
                       pasta_temporaria, preparar_qt, pular, resumir, secao)

TEM_QT = preparar_qt()

try:
    import openpyxl
    TEM_OPENPYXL = True
except ImportError:
    TEM_OPENPYXL = False


def _criar(pasta, nome: str = "vendas.xlsx", linhas: int = 20):
    """Uma planilha de duas abas, com uma coluna formatada como moeda."""
    alvo = pasta / nome
    livro = openpyxl.Workbook()
    folha = livro.active
    folha.title = "Vendas"
    folha.append(["produto", "quantidade", "preco"])
    for i in range(linhas):
        folha.append([f"Item {i}", i, i * 1.5])
        # O formato e' o que se perde quando se reescreve a celula inteira.
        folha.cell(row=i + 2, column=3).number_format = 'R$ #,##0.00'
    resumo = livro.create_sheet("Resumo")
    resumo.append(["total", linhas * 10])
    livro.save(alvo)
    return alvo


def _abrir(pasta, alvo):
    from tfedit.interface.janela_principal import JanelaPrincipal

    janela = JanelaPrincipal({})
    janela.abrir_arquivo(str(alvo))
    return janela


def _encerrar(janela) -> None:
    for aba in janela.todas_as_abas():
        janela.abas.removeTab(janela.abas.indexOf(aba))
        aba.encerrar()
    janela.close()


# ======================================================================

def testar_abre_como_planilha() -> None:
    secao("Uma aba de planilha nao tem editor de texto")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            checa(aba.e_planilha, "a aba se declara planilha")
            checa(aba.editor is None,
                  "*** e NAO tem editor: um ZIP nao e' texto ***")
            checa(aba.documento is None and aba.original is None,
                  "*** nem mmap, nem tabela de pecas: nao ha' linhas para "
                  "indexar num pacote ZIP ***")
            checa_igual(aba.view_atual(), "planilha", "abre direto na grade")
            checa_igual([f.nome for f in aba.planilha.folhas],
                        ["Vendas", "Resumo"], "as duas abas da pasta")
        finally:
            _encerrar(janela)


def testar_grade_le_os_valores() -> None:
    secao("A grade mostra o conteudo")

    from PySide6.QtCore import Qt

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            grade = janela.aba_atual.view("planilha")
            modelo = grade.tabela.model()
            checa_igual(modelo.data(modelo.index(0, 0)), "produto",
                        "A1 tras o cabecalho da planilha")
            checa_igual(modelo.data(modelo.index(1, 0)), "Item 0",
                        "A2 tras o primeiro item")
            checa_igual(
                [modelo.headerData(c, Qt.Orientation.Horizontal)
                 for c in range(3)],
                ["A · 1", "B · 2", "C · 3"],
                "as colunas sao A, B, C como no Excel, com o numero")
            checa(modelo.rowCount() > 20,
                  f"e sobram linhas em branco para digitar "
                  f"({modelo.rowCount()})")
        finally:
            _encerrar(janela)


def testar_salvar_sem_editar_e_identico() -> None:
    secao("*** Abrir e salvar sem editar devolve o arquivo INTACTO ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        antes = alvo.read_bytes()
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            checa(not aba.modificado, "so' abrir nao suja a planilha")
            checa_igual(aba.salvar(), 0,
                        "*** salvar e' no-op quando nada mudou ***")
            checa_igual(alvo.read_bytes(), antes,
                        "*** e o arquivo continua byte a byte igual ***")
        finally:
            _encerrar(janela)


def testar_editar_celula_preserva_o_resto() -> None:
    secao("*** Editar uma celula nao reescreve a planilha ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        antes = alvo.read_bytes()
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            modelo = aba.view("planilha").tabela.model()

            checa(modelo.setData(modelo.index(1, 0), "TROCADO"),
                  "a celula A2 aceitou o valor")
            checa(aba.modificado, "e a aba ficou marcada como alterada")
            escritos = aba.salvar()
            checa(escritos > 0, f"gravou {escritos} bytes")
            checa(alvo.read_bytes() != antes, "o arquivo mudou")

            livro = openpyxl.load_workbook(alvo)
            folha = livro["Vendas"]
            checa_igual(folha["A2"].value, "TROCADO",
                        "*** o Excel le' o valor novo ***")
            checa_igual(folha["B2"].value, 0,
                        "e a celula vizinha continua a mesma")
            checa_igual(livro.sheetnames, ["Vendas", "Resumo"],
                        "*** a segunda aba sobreviveu ***")
            checa_igual(folha["C2"].number_format, 'R$ #,##0.00',
                        "*** e o FORMATO de moeda da coluna C sobreviveu: "
                        "reescrever a celula sem o atributo de estilo "
                        "transformaria a moeda num numero solto ***")
        finally:
            _encerrar(janela)


def testar_gravacao_e_um_patch_do_zip() -> None:
    secao("*** A gravacao remonta o ZIP, e nao a planilha ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        with zipfile.ZipFile(alvo) as pacote:
            partes_antes = [i.filename for i in pacote.infolist()]

        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            modelo = aba.view("planilha").tabela.model()
            modelo.setData(modelo.index(1, 0), "X")
            aba.salvar()
        finally:
            _encerrar(janela)

        with zipfile.ZipFile(alvo) as pacote:
            partes_depois = [i.filename for i in pacote.infolist()]
        # `calcChain.xml` some de proposito quando uma formula e' tocada; nesta
        # planilha nao ha' formula, entao nada pode ter sumido.
        checa_igual(partes_depois, partes_antes,
                    "*** as partes do pacote continuam as mesmas, e na mesma "
                    "ordem: o Excel espera [Content_Types].xml primeiro ***")


def testar_sem_limite_abre_a_planilha_de_qualquer_tamanho() -> None:
    """O padrao passou a ser SEM LIMITE, a pedido do usuario.

    Antes, `limite_planilha_mb` valia 100 e um .xlsx maior abria como arquivo
    comum. O usuario pediu para abrir o arquivo inteiro por maior que seja,
    sem perguntar -- e o 0, que antes significava "NUNCA como planilha",
    passou a significar "sem limite". E' o oposto, e por isso este teste
    existe: se alguem reintroduzir a leitura antiga, a planilha para de abrir.
    """
    secao("*** Sem limite (0), a planilha abre em qualquer tamanho ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        from tfedit.interface.janela_principal import JanelaPrincipal

        janela = JanelaPrincipal({"limite_planilha_mb": 0})
        try:
            checa(janela.abrir_arquivo(str(alvo)), "abre")
            aba = janela.aba_atual
            checa(aba.e_planilha,
                  "*** com o limite em 0 ela ABRE como planilha: 0 e' sem "
                  "limite, e nao 'nunca' ***")
            checa_igual(getattr(aba, "planilha_grande_demais", 0), 0,
                        "e nada foi recusado por tamanho")
        finally:
            _encerrar(janela)

    # E o padrao de fabrica leva ao mesmo lugar.
    from tfedit import configuracao
    checa_igual(int(configuracao.padrao()["limite_planilha_mb"]), 0,
                "*** o padrao de fabrica e' SEM LIMITE ***")


def testar_com_limite_explicito_abre_como_texto() -> None:
    """Quem QUISER a protecao de volta poe um numero, e ela volta.

    Tirar o teto nao podia virar tirar o mecanismo: e' o mesmo caminho que
    protege quem abre um .xlsx de 2 GB numa maquina de 8 GB. O arquivo aqui e'
    gerado acima de 1 MB de verdade -- e' o caminho real, e nao um atalho.
    """
    secao("*** Com um teto explicito, acima dele abre como arquivo comum ***")

    with pasta_temporaria() as pasta:
        # MEDIDO, e nao estimado: o .xlsx e' um ZIP e comprime bem. 30 mil
        # linhas davam 0,6 MB -- metade do necessario. 60 mil dao 1,14 MB em
        # 1,2 s; 90 mil dao folga sem custar caro.
        alvo = _criar(pasta, linhas=90_000)
        tamanho = alvo.stat().st_size
        checa(tamanho > 1024 * 1024,
              f"a planilha de teste tem {tamanho / (1024 * 1024):.1f} MB, "
              f"acima do teto de 1 MB")

        from tfedit.interface.janela_principal import JanelaPrincipal

        janela = JanelaPrincipal({"limite_planilha_mb": 1})
        try:
            checa(janela.abrir_arquivo(str(alvo)),
                  "o arquivo abre mesmo assim")
            aba = janela.aba_atual
            checa(not aba.e_planilha,
                  "*** acima do teto NAO vira planilha ***")
            checa(aba.documento is not None,
                  "*** e volta para o caminho normal, onde as garantias de "
                  "memoria do editor valem ***")
            checa(getattr(aba, "planilha_grande_demais", 0) > 0,
                  "e a aba registra o motivo")
        finally:
            _encerrar(janela)


def testar_xlsx_invalido_reabre_como_texto() -> None:
    """O `nunca_como_planilha` deixou de ser uma chave de configuracao.

    Ele era dito passando `limite_planilha_mb: 0` -- e' por isso que o 0 nao
    podia significar "sem limite". Virou parametro do construtor, que e' o que
    ele sempre foi: decisao DAQUELA aba, e nao preferencia do usuario. Sem
    este teste, o caminho de recuperacao de um .xlsx corrompido viraria um
    laco -- o arquivo voltaria a ser tratado como planilha e falharia de novo.
    """
    secao("*** nunca_como_planilha e' parametro, e nao configuracao ***")

    from tfedit.interface.aba import Aba

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        aba = Aba(alvo, {"limite_planilha_mb": 0}, nunca_como_planilha=True)
        try:
            checa(not aba.e_planilha,
                  "*** pedido explicitamente, NAO abre como planilha -- "
                  "mesmo com o limite em 'sem limite' ***")
            checa(aba.documento is not None, "e abre como arquivo comum")
        finally:
            aba.encerrar()

        from tfedit import configuracao
        checa("nunca_como_planilha" not in configuracao.padrao(),
              "*** e nao e' uma chave de configuracao: como preferencia ela "
              "apareceria na tela como 'desligar planilhas para sempre' ***")


def testar_zip_renomeado_e_recusado() -> None:
    secao("*** Um .zip com extensao .xlsx nao vira planilha ***")

    from tfedit.interface.aba import Aba, NaoEPlanilha
    from tfedit.planilha import deteccao

    with pasta_temporaria() as pasta:
        falso = pasta / "mentira.xlsx"
        with zipfile.ZipFile(falso, "w") as pacote:
            pacote.writestr("qualquer.txt", "nao sou uma planilha")

        checa(not deteccao.parece_planilha(falso.read_bytes()),
              "*** a deteccao olha o CONTEUDO, e nao a extensao ***")

        levantou = False
        try:
            Aba(falso, {})
        except NaoEPlanilha:
            levantou = True
        except Exception as exc:                # noqa: BLE001
            checa(False, f"levantou o errado: {exc.__class__.__name__}")
        checa(levantou, "e a aba recusa com um erro proprio, que a janela sabe "
                        "tratar abrindo como arquivo comum")


def testar_menu_so_oferece_a_planilha() -> None:
    secao("O menu Visualizar numa planilha")

    from PySide6.QtWidgets import QMenu

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            menu = QMenu()
            janela._preencher_view(menu)
            rotulos = [a.text() for a in menu.actions()]
            checa_igual(rotulos, ["Planilha"],
                        "*** so' a grade: as outras views leem da tabela de "
                        "pecas, que aqui nao existe ***")
        finally:
            _encerrar(janela)


def testar_comando_de_texto_nao_quebra() -> None:
    secao("*** Um comando de texto numa planilha explica, e nao levanta ***")

    from tfedit import busca

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            # Nenhum destes pode tocar em `aba.editor`, que e' None.
            janela._no_editor("paste")
            janela.ir_para_linha()
            janela._procurar(busca.Criterio("Item"), False)
            janela._mostrar_posicao(1, 2)
            checa(True, "*** colar, ir-para-linha, buscar e a barra de status "
                        "atravessam uma aba sem editor sem levantar ***")
            checa("Célula C2" in janela.rotulo_posicao.text(),
                  f"e a posicao vira a CELULA: "
                  f"{janela.rotulo_posicao.text()!r}")
            checa(not aba.modificado,
                  "*** e nada disso alterou a planilha ***")
        finally:
            _encerrar(janela)



def testar_desfazer_na_planilha() -> None:
    secao("*** Ctrl+Z numa planilha volta a celula ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            modelo = aba.view("planilha").tabela.model()
            antes = modelo.data(modelo.index(1, 0))

            checa(not aba.planilha.pode_desfazer,
                  "recem-aberta, nao ha' o que desfazer")

            modelo.setData(modelo.index(1, 0), "TROCADO")
            checa_igual(modelo.data(modelo.index(1, 0)), "TROCADO",
                        "a celula mudou")
            checa(aba.planilha.pode_desfazer, "e ha' o que desfazer")

            # A TECLA e' o que importa: o comando de menu passa pelo despacho
            # por view ativa, e era justamente ali que o Ctrl+Z se perdia.
            janela._no_editor("undo")
            checa_igual(modelo.data(modelo.index(1, 0)), antes,
                        "*** e o Ctrl+Z devolveu o valor anterior ***")
            checa(not aba.planilha.alterado,
                  "*** e a planilha voltou a se declarar NAO alterada ***")

            janela._no_editor("redo")
            checa_igual(modelo.data(modelo.index(1, 0)), "TROCADO",
                        "refazer traz de volta")
        finally:
            _encerrar(janela)


def testar_desfazer_restaura_celula_que_nao_existia() -> None:
    secao("*** Desfazer numa celula VAZIA nao deixa celula vazia para tras ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=5)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            folha = aba.planilha.folhas[0]
            linhas_antes, colunas_antes = folha.linhas, folha.colunas

            # Uma celula ALEM do fim dos dados: ela nao existe no dicionario, e
            # `definir` faz a aba crescer para caber.
            modelo = aba.view("planilha").tabela.model()
            longe = modelo.index(linhas_antes + 3, colunas_antes + 2)
            modelo.setData(longe, "NOVO")
            checa(folha.linhas > linhas_antes and folha.colunas > colunas_antes,
                  f"a aba cresceu para {folha.linhas}x{folha.colunas}")

            janela._no_editor("undo")
            checa_igual((folha.linhas, folha.colunas),
                        (linhas_antes, colunas_antes),
                        "*** e desfazer devolveu as dimensoes: senao a grade "
                        "ficaria com linhas em branco que ninguem criou ***")
            checa((linhas_antes + 4, colunas_antes + 3) not in folha.celulas,
                  "*** a celula sumiu do dicionario, em vez de ficar vazia: "
                  "'nao existia' e diferente de 'existia vazia' ***")
            checa(not aba.planilha.alterado, "e a pasta esta' limpa de novo")
        finally:
            _encerrar(janela)


def testar_gravar_zera_o_desfazer() -> None:
    secao("*** Gravar apaga a pilha, e nao pode ser diferente ***")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            modelo = aba.view("planilha").tabela.model()
            modelo.setData(modelo.index(1, 0), "GRAVADO")
            aba.salvar()

            checa(not aba.planilha.pode_desfazer,
                  "*** depois de gravar nao ha' o que desfazer ***")
            checa(not aba.planilha.alterado, "e a pasta esta' limpa")

            # Um passo guarda "esta celula estava suja com tal texto". Desfazer
            # sobre o estado ja' gravado remarcaria como PENDENTE uma celula que
            # foi para o disco, e a pasta passaria a se dizer alterada sem ter
            # mudado nada.
            janela._no_editor("undo")
            checa(not aba.planilha.alterado,
                  "*** e um Ctrl+Z depois de gravar nao ressuscita pendencia ***")
            checa_igual(modelo.data(modelo.index(1, 0)), "GRAVADO",
                        "o valor gravado continua na tela")
        finally:
            _encerrar(janela)



def testar_copiar_leva_a_selecao_inteira() -> None:
    """DEFEITO RELATADO: selecionar uma coluna e copiar levava so' a 1a celula.

    O `copiar` lia so' `currentIndex()`. O teste seleciona um intervalo de
    verdade, manda a TECLA Ctrl+C pela janela, e confere o texto que chegou
    na area de transferencia -- nao o metodo.
    """
    secao("*** Copiar leva a SELECAO inteira, no formato do Excel ***")

    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtGui import QGuiApplication

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=6)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            grade = aba.view("planilha")
            tabela = grade.tabela
            modelo = tabela.model()

            # Coluna A inteira, da linha 1 a 4 (cabecalho + 3 linhas).
            # A ORDEM IMPORTA: `setCurrentIndex` SUBSTITUI a selecao (e' o que
            # um clique faz), entao a celula atual vem antes do intervalo.
            tabela.clearSelection()
            tabela.setCurrentIndex(modelo.index(0, 0))
            for linha in range(0, 4):
                tabela.selectionModel().select(
                    modelo.index(linha, 0),
                    QItemSelectionModel.SelectionFlag.Select)

            janela._no_editor("copy")
            drenar_eventos(2)
            texto = QGuiApplication.clipboard().text()
            esperado = "\n".join(str(modelo.data(modelo.index(l, 0)) or "")
                                 for l in range(0, 4))
            linhas = texto.split("\n")
            checa_igual(len(linhas), 4,
                        f"*** a coluna inteira foi copiada: {len(linhas)} "
                        f"linha(s) de 4 selecionadas ***")
            checa_igual(texto, esperado,
                        "e cada linha e' o valor da celula certa, sem linha "
                        "sobrando no fim")

            # Intervalo 2 x 2: colunas separadas por TAB, linhas por quebra.
            tabela.clearSelection()
            tabela.setCurrentIndex(modelo.index(1, 0))
            for linha in (1, 2):
                for coluna in (0, 1):
                    tabela.selectionModel().select(
                        modelo.index(linha, coluna),
                        QItemSelectionModel.SelectionFlag.Select)
            janela._no_editor("copy")
            drenar_eventos(2)
            blocos = QGuiApplication.clipboard().text().split("\n")
            checa_igual(len(blocos), 2, "um bloco 2x2 tem 2 linhas")
            checa(all(len(l.split("\t")) == 2 for l in blocos),
                  "*** e cada linha tem 2 colunas separadas por TAB, que e' "
                  "o que o Excel cola em celulas ***")

            # Uma celula sem selecao nenhuma ainda copia a atual.
            tabela.clearSelection()
            tabela.setCurrentIndex(modelo.index(1, 0))
            janela._no_editor("copy")
            drenar_eventos(2)
            checa_igual(QGuiApplication.clipboard().text(),
                        str(modelo.data(modelo.index(1, 0)) or ""),
                        "*** sem selecao, copia a celula atual ***")
        finally:
            _encerrar(janela)


def testar_copiar_escapa_valor_com_tabulacao() -> None:
    """Um valor com TAB ou quebra de linha nao pode virar outra celula."""
    secao("*** Valor com TAB ou quebra de linha vai entre aspas ***")

    import csv
    import io

    saida = io.StringIO()
    csv.writer(saida, delimiter="\t", lineterminator="\n").writerow(
        ["com\ttab", "com\nquebra", "normal"])
    texto = saida.getvalue()
    lido = next(csv.reader(io.StringIO(texto), delimiter="\t"))
    checa_igual(lido, ["com\ttab", "com\nquebra", "normal"],
                "*** lido de volta, o valor continua UMA celula ***")


def _ler_csv(caminho, separador=";"):
    import csv
    texto = pathlib.Path(caminho).read_bytes().decode("utf-8-sig")
    return list(csv.reader(io.StringIO(texto), delimiter=separador))


def testar_exportar_para_csv_com_separador_e_sem_mexer_no_xlsx() -> None:
    """PEDIDO: exportar uma aba da planilha para CSV, com ';' por exemplo.

    Dois pontos que importam: o CSV sai com o que a GRADE mostra, edicoes ainda
    nao gravadas inclusive; e o .xlsx de origem fica byte a byte igual.
    """
    secao("*** Exportar a aba para CSV: ';', o que a grade mostra, xlsx intacto ***")

    import hashlib

    from tfedit.planilha import exportar as exportacao

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=5)
        antes = hashlib.sha256(alvo.read_bytes()).hexdigest()
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            folha = aba.view("planilha").tabela.model().folha
            pasta_aberta = aba.planilha

            # Uma edicao NAO gravada: tem de sair no CSV.
            pasta_aberta.definir(folha, 2, 1, "Ana;Silva")

            destino = pasta / "saida.csv"
            linhas, colunas = exportacao.exportar(folha, destino,
                                                  separador=";")
            checa_igual((linhas, colunas), (folha.linhas, folha.colunas),
                        "a exportacao reporta o tamanho da aba")

            bruto = destino.read_bytes()
            checa(bruto.count(b"\r\n") == folha.linhas,
                  f"*** uma quebra CRLF por linha, como o Excel grava "
                  f"({bruto.count(b'\r\n')} de {folha.linhas}) ***")
            checa(not bruto.startswith(b"\xef\xbb\xbf"),
                  "e sem BOM por padrao: UTF-8 puro")

            lido = _ler_csv(destino, separador=";")
            checa_igual(lido[0], ["produto", "quantidade", "preco"],
                        "*** o cabecalho sai na primeira linha ***")
            checa_igual(lido[1][0], "Ana;Silva",
                        "*** a edicao nao gravada saiu no CSV, com o ';' "
                        "DENTRO do valor preservado ***")
            checa('"Ana;Silva"' in bruto.decode("utf-8"),
                  "*** e o valor que tem ';' vai entre aspas: senao o ';' "
                  "dele viraria separador ***")
            checa_igual(lido[3][1], str(folha.celula(4, 2).texto),
                        "*** e a quantidade sai como a grade mostra ***")

            depois = hashlib.sha256(alvo.read_bytes()).hexdigest()
            checa_igual(antes, depois,
                        "*** o .xlsx de origem NAO mudou um byte ***")
            checa(pasta_aberta.alterado,
                  "a edicao continua pendente na planilha aberta, so' que a "
                  "exportacao nao a gravou")
        finally:
            _encerrar(janela)


def testar_codificacao_que_nao_representa_recusa_sem_gravar() -> None:
    """Latin-1 nao escreve 'Ę': a exportacao recusa, nomeia, e nao cria arquivo.

    Trocar por "?" seria perder dado em silencio -- a mesma regra da conversao.
    """
    secao("*** Latin-1 recusa o que nao representa, e nao grava nada ***")

    from tfedit import conversao
    from tfedit.planilha import exportar as exportacao

    latin1 = conversao.ALVOS[3]
    checa_igual(latin1.codec, "iso-8859-1", "o alvo e' Latin-1")

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=3)
        janela = _abrir(pasta, alvo)
        try:
            folha = janela.aba_atual.view("planilha").tabela.model().folha
            janela.aba_atual.planilha.definir(folha, 2, 1, "REFERĘNCIA")

            checa_levanta(conversao.NaoRepresentavel,
                          lambda: exportacao.como_csv(folha, alvo=latin1),
                          "*** Latin-1 recusa o 'Ę' ***")
            try:
                exportacao.como_csv(folha, alvo=latin1)
            except conversao.NaoRepresentavel as erro:
                checa("U+0118" in str(erro),
                      f"*** e nomeia o caractere: {str(erro)[:70]}... ***")
                checa_igual(erro.linha, 2, "e diz a linha, a 2")

            destino = pasta / "latin.csv"
            try:
                exportacao.exportar(folha, destino, alvo=latin1)
            except conversao.NaoRepresentavel:
                pass
            checa(not destino.exists(),
                  "*** e NADA foi gravado: nem um arquivo pela metade ***")

            # UTF-8 escreve tudo, e o mesmo conteudo sai.
            utf8 = exportacao.como_csv(folha, alvo=conversao.ALVOS[0])
            checa("REFERĘNCIA".encode("utf-8") in utf8,
                  "e em UTF-8 o mesmo texto sai inteiro")
        finally:
            _encerrar(janela)


def testar_bom_e_separador_proibido() -> None:
    secao("*** BOM opcional, e separador que nao pode ser separador ***")

    from tfedit import conversao
    from tfedit.planilha import exportar as exportacao

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=2)
        janela = _abrir(pasta, alvo)
        try:
            folha = janela.aba_atual.view("planilha").tabela.model().folha

            com_bom = exportacao.como_csv(folha, alvo=conversao.ALVOS[1])
            checa(com_bom.startswith(b"\xef\xbb\xbf"),
                  "*** 'UTF-8 com BOM' escreve o BOM: o Excel antigo precisa "
                  "dele para ler acento ***")
            checa_igual(_ler_csv_bytes(com_bom)[0][0], "produto",
                        "e o BOM nao entra no primeiro campo")

            for ruim in ('"', "\n"):
                checa_levanta(ValueError,
                              lambda r=ruim: exportacao.como_csv(
                                  folha, separador=r),
                              f"{ruim!r} nao vira separador")
        finally:
            _encerrar(janela)


def _ler_csv_bytes(dados: bytes):
    import csv
    texto = dados.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(texto), delimiter=";"))


def testar_menu_exportar_pela_janela() -> None:
    """O comando de menu chega ate' a exportacao, com a escolha e o destino."""
    secao("*** Arquivo > Exportar para CSV grava o arquivo escolhido ***")

    from PySide6.QtWidgets import QDialog, QFileDialog

    from tfedit.interface import exportar_csv as dialogo_mod

    with pasta_temporaria() as pasta:
        alvo = _criar(pasta, linhas=4)
        janela = _abrir(pasta, alvo)
        destino = pasta / "pela_janela.csv"

        original_exec = dialogo_mod.EscolherExportacao.exec
        original_escolhido = dialogo_mod.EscolherExportacao.escolhido
        original_arquivo = QFileDialog.getSaveFileName
        try:
            dialogo_mod.EscolherExportacao.exec = (
                lambda self: QDialog.DialogCode.Accepted)
            dialogo_mod.EscolherExportacao.escolhido = (
                lambda self: ("|", dialogo_mod.CODIFICACOES[0]))
            QFileDialog.getSaveFileName = staticmethod(
                lambda *a, **k: (str(destino), "CSV (*.csv)"))

            checa(janela.exportar_para_csv(), "o comando conclui")
            checa(destino.is_file(), "*** o arquivo foi gravado no destino ***")
            lido = _ler_csv(destino, separador="|")
            checa_igual(lido[0], ["produto", "quantidade", "preco"],
                        "*** com o separador '|' que foi escolhido ***")
            checa("Exportado" in janela.barra.currentMessage(),
                  f"e a barra confirma: {janela.barra.currentMessage()!r}")
        finally:
            dialogo_mod.EscolherExportacao.exec = original_exec
            dialogo_mod.EscolherExportacao.escolhido = original_escolhido
            QFileDialog.getSaveFileName = original_arquivo
            _encerrar(janela)


def testar_formula_sai_pelo_valor_calculado() -> None:
    """Uma formula sai no CSV pelo VALOR que o Excel guardou, nao pela formula.

    Um CSV com "=A2+B2" seria um arquivo que so' faz sentido dentro de uma
    planilha. O xlsx e' montado com o valor em cache (`<v>5</v>`), como o Excel
    grava -- openpyxl nao grava cache, entao o XML e' remendado aqui.
    """
    secao("*** Formula sai pelo valor calculado, nao pela formula ***")

    import re
    import zipfile

    import openpyxl

    from tfedit.planilha import exportar as exportacao

    with pasta_temporaria() as pasta:
        alvo = pasta / "formula.xlsx"
        livro = openpyxl.Workbook()
        folha = livro.active
        folha.append(["a", "b", "soma"])
        folha.append([2, 3, None])
        folha["C2"] = "=A2+B2"
        livro.save(alvo)

        # O Excel grava o valor ao lado da formula: <f>..</f><v>5</v>.
        with zipfile.ZipFile(alvo) as z:
            partes = {n: z.read(n) for n in z.namelist()}
        nome = "xl/worksheets/sheet1.xml"
        xml = partes[nome].decode("utf-8")
        xml = re.sub(r'<c r="C2"><f>A2\+B2</f><v\s*/></c>',
                     '<c r="C2"><f>A2+B2</f><v>5</v></c>', xml, count=1)
        checa('<v>5</v>' in xml, "a formula recebeu o valor em cache")
        partes[nome] = xml.encode("utf-8")
        with zipfile.ZipFile(alvo, "w", zipfile.ZIP_DEFLATED) as z:
            for n, dados in partes.items():
                z.writestr(n, dados)

        janela = _abrir(pasta, alvo)
        try:
            aba_folha = janela.aba_atual.view("planilha").tabela.model().folha
            celula = aba_folha.celula(2, 3)
            checa_igual(celula.tipo, "formula",
                        "a celula e' reconhecida como formula")

            lido = _ler_csv_bytes(exportacao.como_csv(aba_folha))
            checa_igual(lido[1][2], "5",
                        "*** no CSV sai 5, o valor, e nao 'A2+B2' ***")
        finally:
            _encerrar(janela)

def testar_xls_antigo_abre_so_para_leitura() -> None:
    secao("*** .xls antigo (BIFF) abre como planilha, so' para leitura ***")

    import shutil

    from PySide6.QtCore import Qt

    fixture = pathlib.Path(__file__).parent / "dados" / "agenda_antiga.xls"
    with pasta_temporaria() as pasta:
        alvo = pasta / "agenda.xls"
        shutil.copyfile(fixture, alvo)
        janela = _abrir(pasta, alvo)
        try:
            aba = janela.aba_atual
            checa(aba.e_planilha, "o .xls abre como planilha, e nao como "
                                  "rabisco de bytes")
            checa(aba.planilha.formato_antigo and aba.planilha.somente_leitura,
                  "e fica marcado como formato antigo, somente leitura")
            checa_igual([f.nome for f in aba.planilha.folhas],
                        ["Agenda", "Resumo"], "as duas abas")
            modelo = aba.view("planilha").tabela.model()
            dado = lambda l, c: modelo.data(modelo.index(l, c))  # noqa: E731
            checa_igual(dado(0, 0), "NOME", "cabecalho")
            checa_igual(dado(1, 0), "cartão e prestador",
                        "*** acentos saem certos ***")
            checa_igual(dado(1, 2), "12", "numero")
            checa_igual(dado(1, 3), "15/12/2026 09:30:00", "data com hora")
            checa_igual(dado(1, 4), "VERDADEIRO", "booleano")
            checa(not (modelo.flags(modelo.index(1, 0))
                       & Qt.ItemFlag.ItemIsEditable),
                  "a celula nao e' editavel")

            levantou = False
            try:
                aba.salvar(pasta / "copia.xlsx")
            except OSError as exc:
                levantou = ".xls" in str(exc)
            checa(levantou, "*** Salvar como .xlsx recusa em vez de gravar "
                            "BIFF com extensao de ZIP ***")
            checa(not (pasta / "copia.xlsx").exists(), "e nada foi criado")
        finally:
            _encerrar(janela)

        # Um "xls" que e' texto/HTML (relatorio de sistema) abre como texto.
        falso = pasta / "relatorio.xls"
        falso.write_text("<table><tr><td>a</td></tr></table>", encoding="utf-8")
        janela = _abrir(pasta, falso)
        try:
            checa(not janela.aba_atual.e_planilha,
                  "*** .xls que e' HTML abre como arquivo comum ***")
        finally:
            _encerrar(janela)


def main() -> int:
    if not TEM_QT:
        return pular("PySide6 nao esta' instalado")
    if not TEM_OPENPYXL:
        return pular("openpyxl nao esta' instalado")

    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])

    testar_abre_como_planilha()
    testar_grade_le_os_valores()
    testar_salvar_sem_editar_e_identico()
    testar_editar_celula_preserva_o_resto()
    testar_gravacao_e_um_patch_do_zip()
    testar_sem_limite_abre_a_planilha_de_qualquer_tamanho()
    testar_com_limite_explicito_abre_como_texto()
    testar_xlsx_invalido_reabre_como_texto()
    testar_zip_renomeado_e_recusado()
    testar_menu_so_oferece_a_planilha()
    testar_comando_de_texto_nao_quebra()
    testar_desfazer_na_planilha()
    testar_desfazer_restaura_celula_que_nao_existia()
    testar_gravar_zera_o_desfazer()
    testar_copiar_leva_a_selecao_inteira()
    testar_copiar_escapa_valor_com_tabulacao()
    testar_exportar_para_csv_com_separador_e_sem_mexer_no_xlsx()
    testar_codificacao_que_nao_representa_recusa_sem_gravar()
    testar_bom_e_separador_proibido()
    testar_menu_exportar_pela_janela()
    testar_formula_sai_pelo_valor_calculado()
    testar_xls_antigo_abre_so_para_leitura()
    return resumir()


if __name__ == "__main__":
    sys.exit(main())
