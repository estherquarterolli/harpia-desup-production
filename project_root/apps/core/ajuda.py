"""Conteúdo do tutorial guiado ("?") das páginas da DESUP e das unidades.

Cada entrada é indexada pelo nome da rota (`request.resolver_match.view_name`) e
alimenta o tutorial exibido por `apps.core.context_processors.ajuda_pagina`.
Ao criar ou alterar uma função da tela, atualize o passo correspondente.

Todo passo aponta para um elemento real da tela e, quando a função vive em um
popup, o tutorial abre esse popup de verdade e o fecha ao sair do passo:

- `alvo`: seletores CSS tentados em ordem (o primeiro visível é destacado). Um item
  `rota:<nome da url>` vira o link que aponta para essa rota.
- `abrir`: seletores clicados em sequência antes de destacar (abre popup, aba ou filtro).
- `fechar`: o que desfazer ao sair do passo. Um seletor simples esconde o popup;
  `clicar:<seletor>` clica no elemento; `alternar:<seletor>` clica só se ele estiver
  expandido (`aria-expanded="true"`).
- `requisito`: aviso exibido quando o destaque principal não existe na tela agora
  (ex.: ainda não há dados).
"""


def _passo(titulo, texto, alvo, abrir=(), fechar=(), requisito=''):
    return {
        'titulo': titulo,
        'texto': texto,
        'alvo': [alvo] if isinstance(alvo, str) else list(alvo),
        'abrir': [abrir] if isinstance(abrir, str) else list(abrir),
        'fechar': [fechar] if isinstance(fechar, str) else list(fechar),
        'requisito': requisito,
    }


_ABA_VISAO = 'clicar:.aba-btn[data-aba="visao"]'
_MODAL_ABERTO = ':not(.hidden) > div'

AJUDA_PAGINAS = {
    'dashboard_desup': {
        'titulo': 'Dashboard',
        'resumo': 'Visão institucional com a conformidade das unidades, pontos de atenção, a situação dos professores de toda a rede e os seus atalhos pessoais.',
        'funcionalidades': [
            'Acompanhar o corpo docente, o percentual de conformidade, as unidades conformes e os pontos de atenção clicáveis.',
            'Consultar professores de toda a rede por nome, ID funcional, matrícula, unidade e vínculo empregatício, com detalhamento por linha.',
            'Criar atalhos pessoais para as páginas que você mais usa.',
        ],
        'passos': [
            _passo('Leia os indicadores', 'Veja o corpo docente, o percentual de conformidade, as unidades conformes (passe o mouse para abrir as unidades com pendências) e os pontos de atenção clicáveis.',
                   ['[data-tour="dash-resumo"]']),
            _passo('Consulte um professor', 'Busque por nome, ID funcional ou matrícula e filtre por unidade e vínculo empregatício. A lista mostra cargo, vínculo, unidades, situação e carga horária; clique na linha para abrir o detalhamento da alocação.',
                   ['input[placeholder^="Buscar"]', '.prof-table-panel', '.prof-list-shell']),
            _passo('Adicione atalhos', 'Clique em "Adicionar atalho", marque as páginas desejadas e confirme. Elas ficam no topo do dashboard.',
                   '#modalAddAtalho > div', abrir='button[onclick="abrirAdicionarAtalho()"]', fechar='#modalAddAtalho'),
            _passo('Remova um atalho', 'Clique no ícone de remoção sobre o atalho. A remoção é imediata, apenas no seu painel, e não afeta outros usuários.',
                   'button[title="Remover atalho"]',
                   requisito='Este passo aparece depois que você adicionar algum atalho.'),
        ],
    },
    'core:unidade_list': {
        'titulo': 'Unidades',
        'resumo': 'Cadastro das unidades de ensino, cursos vinculados e acompanhamento do preenchimento da carga horária.',
        'funcionalidades': [
            'Ver o resumo de unidades totais, ativas, inativas e cursos ativos.',
            'Buscar unidades por nome ou sigla e filtrar por situação.',
            'Acompanhar o percentual de carga preenchida e abrir os componentes curriculares ofertados de cada unidade.',
            'Cadastrar e editar unidades e acessar os cursos de cada uma.',
        ],
        'passos': [
            _passo('Busque a unidade', 'Digite parte do nome ou da sigla para localizar uma unidade.', '#unidade-busca'),
            _passo('Filtre por situação', 'Mostre todas, só as unidades ativas ou só as inativas.', '#unidade-status'),
            _passo('Acompanhe o preenchimento', 'A coluna "Preenchimento" mostra o percentual de carga alocada e os componentes completos. Clique em "Ver componentes" para abrir a lista detalhada da unidade.',
                   ['div[id^="modalPreenchimento"]' + _MODAL_ABERTO, 'table'],
                   abrir='button[onclick^="abrirModal(\'modalPreenchimento"]', fechar='div[id^="modalPreenchimento"]',
                   requisito='Aparece quando há unidade com componentes curriculares ofertados em matrizes vigentes.'),
            _passo('Cadastre uma unidade', 'Clique em "Adicionar Unidade", preencha nome e sigla e salve.', 'rota:core:unidade_create'),
            _passo('Abra os cursos', 'O botão "Cursos" leva aos cursos vinculados à unidade.', ['[data-tour="unidade-cursos"]', 'table']),
            _passo('Edite os dados', 'Use "Editar" para corrigir nome, sigla ou situação da unidade.', ['[data-tour="unidade-editar"]', 'table']),
        ],
    },
    'desup_user_list': {
        'titulo': 'Usuários',
        'resumo': 'Contas do sistema: criação de usuários e redefinição de senha.',
        'funcionalidades': [
            'Pesquisar contas por e-mail, nome ou unidade.',
            'Ver perfil, unidade, último acesso e status de cada conta.',
            'Criar usuários (DESUP ou Coordenador de Unidade) e redefinir a senha de quem perdeu o acesso.',
        ],
        'passos': [
            _passo('Pesquise a conta', 'Digite o e-mail, o nome ou a unidade no campo de busca e clique em "Buscar".', 'input[placeholder^="E-mail, nome"]'),
            _passo('Confira os dados', 'Cada linha mostra usuário, perfil, unidade, último acesso e status da conta.', 'table'),
            _passo('Crie um usuário', 'Clique em "Criar usuário", informe nome, e-mail, perfil e unidade (obrigatória para Coordenador de Unidade). O usuário recebe um e-mail com o login e a senha padrão para trocar no primeiro acesso.', 'rota:desup_user_create'),
            _passo('Redefina a senha', 'Em "Redefinir senha", confirme na tela seguinte para redefinir imediatamente para a senha padrão e exigir troca no próximo acesso.',
                   ['a[href$="/redefinir-senha/"]', 'table'],
                   requisito='Este botão aparece na linha de cada conta.'),
        ],
    },
    'core:equipe_diretiva_desup': {
        'titulo': 'Equipe diretiva',
        'resumo': 'Cargos da equipe diretiva de cada unidade e a redução de carga horária de quem os ocupa.',
        'funcionalidades': [
            'Cadastrar, editar e excluir cargos da equipe diretiva.',
            'Registrar quem ocupa cada cargo em cada unidade.',
            'Configurar a redução padrão do cargo por unidade, preservando reduções individuais.',
            'Informar e ajustar a redução de carga horária dos ocupantes.',
            'Consultar o histórico de ocupações.',
        ],
        'passos': [
            _passo('Escolha a unidade', 'Selecione a unidade para ver os cargos e a redução de carga dela.', '#equipe-unidade'),
            _passo('Veja a redução total', 'O total de horas semanais de redução da unidade aparece ao lado.',
                   ['[title="Redução total de carga horária da unidade"]', '#equipe-unidade'],
                   requisito='Escolha uma unidade para ver o total.'),
            _passo('Abra um cargo', 'Clique no cargo para ver os ocupantes, a redução de cada um e as ações.',
                   ['div[id^="modalDetalhe"]' + _MODAL_ABERTO, '#equipe-unidade'],
                   abrir='button[data-tour-ocupado] || button[onclick^="abrirModal(\'modalDetalhe"]', fechar='div[id^="modalDetalhe"]',
                   requisito='Escolha uma unidade para listar os cargos.'),
            _passo('Preencha o cargo', 'Em "Preencher cargo" ou "Adicionar ocupante", escolha o professor e informe as datas. A redução inicial segue o padrão do cargo nesta unidade.',
                   ['div[id^="modalPreencher"]' + _MODAL_ABERTO, '#equipe-unidade'],
                   abrir=['button[data-tour-vago] || button[onclick^="abrirModal(\'modalDetalhe"]', 'div[id^="modalDetalhe"]:not(.hidden) button[onclick^="trocarModal"][class*="min-h-11"]'],
                   fechar=['div[id^="modalPreencher"]', 'div[id^="modalDetalhe"]'],
                   requisito='Escolha uma unidade; só cargos que aceitam novo ocupante têm este botão.'),
            _passo('Ajuste a redução', 'Mova a barra de 0 a 20 h ou use "Redução total (20 h)" para marcar 20 h.',
                   ['div[id^="modalReducao"]' + _MODAL_ABERTO, '#equipe-unidade'],
                   abrir=['button[data-tour-ocupado]', 'div[id^="modalDetalhe"]:not(.hidden) button[title="Ajustar redução"]'],
                   fechar=['div[id^="modalReducao"]', 'div[id^="modalDetalhe"]'],
                   requisito='Este passo aparece quando um cargo já tem ocupante.'),
            _passo('Cadastre e exclua cargos', 'Use "Adicionar cargo" para criar. Na engrenagem dentro do cargo, edite os dados do cargo e a redução padrão da unidade; a redução vale só para a unidade selecionada, enquanto a exclusão remove o cargo e seu histórico de todas as unidades.',
                   ['#modalNovoCargo > div', '#equipe-unidade'],
                   abrir='button[onclick="abrirModal(\'modalNovoCargo\')"]', fechar='#modalNovoCargo',
                   requisito='Escolha uma unidade para ver "Adicionar cargo".'),
            _passo('Consulte o histórico', 'Veja as ocupações vigentes e encerradas da unidade.',
                   ['#modalHistorico > div', '#equipe-unidade'],
                   abrir='button[onclick="abrirModal(\'modalHistorico\')"]', fechar='#modalHistorico',
                   requisito='O histórico aparece quando a unidade já teve ocupações.'),
        ],
    },
    'core:solicitacao_professor_list': {
        'titulo': 'Solicitações',
        'resumo': 'Pedidos das unidades para cessão ou cadastro de professores e Regime Adicional de Trabalho (RAT).',
        'funcionalidades': [
            'Ver quantas solicitações estão pendentes, aprovadas e recusadas.',
            'Filtrar por situação, tipo (RAT, cessão, cadastro ou outras), unidade solicitante e vínculo empregatício.',
            'Aprovar ou recusar cada pedido e remover solicitações de cessão ou cadastro da lista.',
        ],
        'passos': [
            _passo('Filtre os pedidos', 'Escolha situação, tipo, unidade solicitante e vínculo empregatício; a lista se atualiza automaticamente.', '#solicitacao-tipo'),
            _passo('Leia a lista', 'Cada linha identifica professor, tipo (RAT, cessão ou cadastro), origem → solicitante, semestre ou vigência, situação e data.', 'table'),
            _passo('Abra um pedido', 'Clique em "Decidir" (ou "Ver" nas já analisadas) para consultar a justificativa e quem solicitou.',
                   ['div[id^="modalSolicitacao"]' + _MODAL_ABERTO, 'table'],
                   abrir='button[onclick^="abrirModal(\'modalSolicitacao"]', fechar='div[id^="modalSolicitacao"]',
                   requisito='Aparece quando houver solicitações na lista.'),
            _passo('Aprove ou recuse', 'Escolha a decisão e registre. A recusa exige motivo; em pedidos de cadastro, você pode abrir o formulário pré-preenchido (salvar o professor conclui a aprovação); em cessão e RAT, a aprovação efetiva o vínculo ou libera as horas adicionais e gera auditoria, notificação e e-mail.',
                   ['div[id^="modalSolicitacao"]:not(.hidden) form', 'table'],
                   abrir='button[onclick^="abrirModal(\'modalSolicitacao"]', fechar='div[id^="modalSolicitacao"]',
                   requisito='Aparece quando houver solicitações pendentes.'),
            _passo('Remova uma solicitação', 'Nas solicitações de cessão ou cadastro, "Remover" exclui o pedido da lista. Pedidos pendentes avisam a unidade; vínculos de pedidos já aprovados são mantidos.',
                   ['div[id^="modalRemoverSolicitacao"]' + _MODAL_ABERTO, 'table'],
                   abrir='button[onclick^="abrirModal(\'modalRemoverSolicitacao"]', fechar='div[id^="modalRemoverSolicitacao"]',
                   requisito='Disponível nas solicitações de cessão ou cadastro.'),
        ],
    },
    'core:alertas_carga_desup': {
        'titulo': 'Alertas e Limites de Carga',
        'resumo': 'Supervisão da carga horária dos professores, cumprimento de RAT, readaptações e disciplinas sem docente.',
        'funcionalidades': [
            'Ver quantas disciplinas estão sem professor, professores com horas livres, em cumprimento de RAT e acima do limite.',
            'Abrir a lista detalhada por trás de cada cartão.',
            'Acompanhar pontos de atenção (equipe diretiva dando aula, múltiplos cargos diretivos e Ensino Médio no Superior).',
            'Registrar, editar e pausar readaptações de professores.',
        ],
        'passos': [
            _passo('Filtre', 'Escolha unidade, curso, ano (semestre), turno e vínculo empregatício. O vínculo filtra indicadores de professores; disciplinas seguem unidade, curso e turno.', '#alertaFiltros'),
            _passo('Leia os cartões', 'Disciplinas sem professor alocado, professores com horas livres, em RAT e acima do limite semanal.', '#alertaCartoes'),
            _passo('Abra uma lista', 'A seta de cada cartão abre a lista detalhada de disciplinas ou professores daquele indicador, incluindo professores em RAT e cálculo de excesso.',
                   '#modalDetalheDisciplinas > div', abrir='button[aria-labelledby="kpi-disciplinas"]', fechar='#modalDetalheDisciplinas'),
            _passo('Veja os pontos de atenção', 'Expanda para consultar equipe diretiva dando aula, professores em mais de um cargo diretivo e professores do Ensino Médio no Superior. Clique no número para ver quem são.',
                   '#pontosLista', abrir='#pontosToggle', fechar='alternar:#pontosToggle'),
            _passo('Use a aba Readaptações', 'Lista os professores readaptados (impedidos de atuar em sala de aula) e permite editar ou pausar imediatamente a readaptação vigente.',
                   '[data-painel="readaptacoes"]', abrir='.aba-btn[data-aba="readaptacoes"]', fechar=_ABA_VISAO),
            _passo('Registre uma readaptação', 'Clique em "Registrar" para cadastrar um professor com restrição funcional para dar aula.',
                   '#modalNovaReadaptacao > div',
                   abrir=['.aba-btn[data-aba="readaptacoes"]', 'button[onclick="abrirModal(\'modalNovaReadaptacao\')"]'],
                   fechar=['#modalNovaReadaptacao', _ABA_VISAO]),
        ],
    },
    'professors:professor_list': {
        'titulo': 'Professores',
        'resumo': 'Cadastro e consulta de professores, com vínculos, carga horária, RAT e readaptação.',
        'funcionalidades': [
            'Ver o resumo de professores no sistema, ativos e afastados.',
            'Pesquisar por nome, ID funcional, matrícula ou área de atuação e filtrar por unidade, vínculo empregatício, carga horária e cargo.',
            'Visualizar colunas de carga por matriz ao selecionar uma unidade e abrir os detalhes de cada docente.',
            'Cadastrar, editar e excluir professores (quando não houver vínculos protegidos).',
        ],
        'passos': [
            _passo('Pesquise', 'Digite nome, ID funcional, matrícula ou área de atuação no campo de busca.', 'input[placeholder^="Nome, ID"]'),
            _passo('Refine com filtros', 'Filtre por unidade, vínculo empregatício, carga horária (CH) e cargo; ao escolher uma unidade, a tabela exibe colunas por matriz vigente. "Limpar" volta ao início.', 'form.filter-grid'),
            _passo('Abra os detalhes', 'Clique no nome do professor para ver unidades, cargo, vínculo, área, setor de origem, cursos e cargas horárias.',
                   ['#professorDetailModal > div', 'table'], abrir='button[onclick="abrirDetalhesProfessor()"]', fechar='#professorDetailModal',
                   requisito='Aparece quando há professores na lista.'),
            _passo('Cadastre', 'Use "Novo Professor", preencha as abas Dados Básicos, Contrato (incluindo carga diferente e RAT de ingresso, se houver) e Área, e salve.', 'rota:professors:professor_create'),
            _passo('Edite ou exclua', 'No detalhe do professor, use "Editar" para corrigir dados, vínculos ou RAT, ou "Excluir" quando não houver alocações protegidas.',
                   ['#professorDetailContent a[href$="/editar/"]', '#professorDetailModal > div', 'table'],
                   abrir='button[onclick="abrirDetalhesProfessor()"]', fechar='#professorDetailModal',
                   requisito='Aparece quando há professores na lista.'),
        ],
    },
    'alloc_curricular': {
        'titulo': 'Alocação Curricular',
        'resumo': 'Distribuição de professores nas disciplinas das matrizes vigentes de cada unidade, organizadas por matriz e turno.',
        'funcionalidades': [
            'Selecionar a unidade e navegar pelos cartões de matrizes vigentes por turno.',
            'Filtrar disciplinas por período e por situação da alocação dentro da matriz.',
            'Escolher o docente de cada disciplina, ou declarar "Sem professor (carência)" ou "Não oferecido".',
            'Acrescentar mais de um docente por disciplina com "Adicionar", atualizando automaticamente as turmas.',
            'Aprovar a alocação da unidade quando não houver pendências, ou desfazer a aprovação.',
        ],
        'passos': [
            _passo('Escolha a unidade', 'Selecione a unidade para carregar os cartões das matrizes curriculares vigentes e o botão de aprovação.', 'select[name="unidade_id"]'),
            _passo('Escolha a matriz e o turno', 'Cada cartão mostra turno, situação (Preenchida ou pendentes), componentes, horas e percentual preenchido. Clique em um cartão para abrir a tabela de disciplinas.',
                   ['.ac-matrix-card', '#filterPeriodo', 'select[name="unidade_id"]'],
                   requisito='Selecione uma unidade na lista de matrizes para ver os cartões.'),
            _passo('Filtre na matriz', 'Dentro da matriz, filtre os componentes por Período e Situação da Alocação (preenchidos, carência, cargo diretivo em sala, readaptado, não oferecido ou não informado).',
                   ['#filterPeriodo', '#filterSituacao', '.ac-matrix-card', 'select[name="unidade_id"]'],
                   requisito='Abra um cartão de matriz para usar os filtros de período e situação.'),
            _passo('Defina o docente', 'Campos ainda não preenchidos mostram "Não informado". Clique em "Docente" e digite para buscar; a escolha salva automaticamente e sinaliza docentes de outra unidade ou da equipe diretiva em sala (readaptados são bloqueados).',
                   ['.ac-dropdown:not(.hidden)', '.ac-docente', '.ac-matrix-card', 'select[name="unidade_id"]'],
                   abrir='.ac-docente .ac-input-wrap', fechar='clicar:body',
                   requisito='Abra uma matriz para alocar docentes nas disciplinas.'),
            _passo('Declare carência ou não oferta', 'No mesmo menu, escolha "Sem professor (carência)" (vermelho) ou "Não oferecido". O ícone de lixeira remove o docente e declara carência.',
                   ['.ac-dropdown:not(.hidden) .ac-fixed-options', '.ac-docente', '.ac-matrix-card', 'select[name="unidade_id"]'],
                   abrir='.ac-docente .ac-input-wrap', fechar='clicar:body',
                   requisito='Abra uma matriz para definir carência ou não oferta.'),
            _passo('Acrescente docentes e turmas', 'Clique em "Adicionar" para incluir outra linha de docente ou carência na mesma disciplina; a coluna "Turmas" atualiza sozinha conforme as linhas (até 20). O botão "×" remove linhas extras.',
                   ['.ac-add', '.ac-turmas-valor', '.ac-matrix-card', 'select[name="unidade_id"]'],
                   requisito='Abra uma matriz para adicionar linhas de docente e turmas.'),
            _passo('Aprove', 'Quando todas as matrizes da unidade estiverem sem pendências, clique em "Aprovar Alocação". "Desfazer aprovação" volta a liberar a edição pela unidade.',
                   ['#approveAllocBtn', '.ac-matrix-card', 'select[name="unidade_id"]'],
                   requisito='Escolha uma unidade para ver o botão de aprovação.'),
        ],
    },
    'extra_curricular:pendencia_list': {
        'titulo': 'Extracurriculares',
        'resumo': 'Análise de justificativas de carga horária extracurricular (TCC, extensão, redução de CH e licenças) dos professores.',
        'funcionalidades': [
            'Alternar entre as abas Pendentes, Reprovados e Aprovados (com contadores por situação).',
            'Pesquisar e filtrar por semestre, tipo de justificativa, unidade e vínculo empregatício.',
            'Definir o total de horas a aprovar, registrar parecer (Aprovado ou Reprovado) com justificativa, excluir ou cancelar aprovação.',
        ],
        'passos': [
            _passo('Pesquise nesta aba', 'A pesquisa consulta docente, ID, processo SEI, justificativa, status, unidade e valores de carga horária.',
                   '#search-extracurricular'),
            _passo('Use os filtros', 'Abra o modal "Filtros" para escolher semestre, tipo de justificativa, unidade e vínculo empregatício.',
                   '#modalFiltrosExtracurriculares .extra-filter-modal-panel',
                   abrir='[data-extra-filter-open]', fechar='#modalFiltrosExtracurriculares'),
            _passo('Navegue pelos pareceres', 'Use as abas Pendentes, Reprovados e Aprovados para acompanhar cada grupo.',
                   ['.extra-tabs', '#pendencias-content']),
            _passo('Dê o parecer ou gerencie', 'Na própria linha, ajuste "Total de horas a aprovar" se necessário, escolha Aprovado ou Reprovado, informe a justificativa e clique em Salvar. "Excluir" remove o registro; em Aprovados, "Cancelar" retira apenas aquela carga horária.',
                   ['.desup-decision-form', '#pendencias-table', '#pendencias-content'],
                   requisito='Aparece quando houver justificativas na lista.'),
        ],
    },
    'courses:matrix_list': {
        'titulo': 'Matrizes',
        'resumo': 'Matrizes curriculares dos cursos: vigentes, rascunhos e histórico.',
        'funcionalidades': [
            'Ver o resumo de matrizes vigentes, rascunhos e histórico.',
            'Pesquisar e filtrar por unidade, curso, status e turno.',
            'Criar, editar, arquivar e reativar matrizes, e consultar componentes na página de detalhes.',
        ],
        'passos': [
            _passo('Pesquise', 'Abra "Filtros e pesquisa" e digite matriz, curso ou unidade.',
                   ['input[placeholder^="Matriz, curso"]', '#matrix-secondary-filters'],
                   abrir='#matrix-secondary-filters:not([open]) > summary', fechar='clicar:#matrix-secondary-filters[open] > summary'),
            _passo('Filtre por unidade, curso, status e turno', 'Mostre matrizes por unidade, curso, turno (Manhã, Tarde, Noite) ou status (Vigentes, Rascunhos ou Histórico).',
                   ['select[name="status"]', '#matrix-secondary-filters'],
                   abrir='#matrix-secondary-filters:not([open]) > summary', fechar='clicar:#matrix-secondary-filters[open] > summary'),
            _passo('Crie uma matriz', 'Clique em "Nova Matriz", informe curso, código, turno e unidades, adicione ou importe componentes (ou duplique outra matriz) e salve como rascunho ou publique.', 'rota:courses:matrix_create'),
            _passo('Edite ou consulte', 'Clique no curso, turno ou código para abrir os componentes e somar cargas; use "Editar Vigente" ou "Editar Rascunho" para alterar.',
                   ['a[href$="/edit/"]', 'table'], requisito='Aparece na linha das matrizes vigentes ou em rascunho.'),
            _passo('Arquive ou reative', 'Em uma matriz vigente, "Arquivar" a envia ao Histórico. No Histórico, "Reativar" a retorna para Vigentes.',
                   ['form[action$="/arquivar/"] button', 'form[action$="/reativar/"] button', 'table'],
                   requisito='Aparece nas linhas de matrizes vigentes ou do histórico.'),
        ],
    },
    'courses:component_list': {
        'titulo': 'Componentes',
        'resumo': 'Catálogo de componentes curriculares (disciplinas) usados nas matrizes.',
        'funcionalidades': [
            'Pesquisar por nome ou código.',
            'Cadastrar, editar e importar componentes por planilha.',
        ],
        'passos': [
            _passo('Pesquise', 'Digite o nome ou o código e clique em "Filtrar". "Limpar" remove o filtro.', '#cc-filter-form'),
            _passo('Cadastre', 'Use "Novo Componente" e informe nome, código, carga horária padrão e créditos.', 'rota:courses:component_create'),
            _passo('Importe em massa', 'Use "Importar Planilha" e envie o arquivo no modelo indicado.', 'rota:courses:component_import'),
            _passo('Edite', 'Clique em "Editar" na linha do componente para corrigir os dados (ou acessar a exclusão no formulário).',
                   ['table a[href*="/editar/"]', 'table a[href*="/componentes/"]', 'table']),
        ],
    },
    'core:janela_list': {
        'titulo': 'Entrega',
        'resumo': 'Janelas de entrega: períodos em que as unidades podem alterar matrizes, alocações e justificativas extracurriculares.',
        'funcionalidades': [
            'Abrir, fechar e reabrir janelas para todas as unidades ou para uma unidade específica.',
            'Pesquisar por semestre, unidade ou status.',
        ],
        'passos': [
            _passo('Pesquise', 'Filtre por semestre, status ou unidade (incluindo janelas globais).', 'form.filter-grid'),
            _passo('Consulte as janelas', 'Veja semestre, unidade (ou "Todas as Unidades"), período e status (Aberto, Fechado ou Reaberto).', 'table'),
            _passo('Crie uma janela', 'Clique em "Nova Janela", informe semestre (AAAA.1 ou AAAA.2), datas e, se quiser, uma unidade específica.', 'rota:core:janela_create'),
            _passo('Reabra ou ajuste', 'Edite a janela para mudar as datas ou selecionar "Aberto" na edição — o sistema registra automaticamente o status "Reaberto".',
                   ['table a[href$="/editar/"]', 'table']),
            _passo('Entenda o bloqueio', 'Fora de uma janela aberta, as unidades ficam bloqueadas e podem solicitar abertura; a DESUP continua podendo editar.', 'table'),
        ],
    },
}


# O coordenador trabalha em algumas das mesmas URLs da DESUP, mas com ações e
# permissões diferentes. Manter um catálogo próprio evita orientar a unidade a
# usar botões que ela não possui (por exemplo, criar professor ou aprovar a
# alocação em nome da DESUP).
AJUDA_PAGINAS_COORDENADOR = {
    'core:rat_unidade': {
        'titulo': 'Regime Adicional de Trabalho (RAT)',
        'resumo': 'Solicitação de horas semanais adicionais para um professor da unidade, sujeita à análise da DESUP e limitada ao período de vigência aprovado.',
        'funcionalidades': [
            'Solicitar RAT para professor vinculado à unidade, com ID funcional cadastrado e carga horária regular completa.',
            'Conferir a identidade e a carga do professor antes de enviar.',
            'Acompanhar as solicitações da unidade e o motivo da decisão da DESUP.',
        ],
        'passos': [
            _passo('Selecione o professor', 'Escolha um professor vinculado à sua unidade. O ID funcional e o nome completo são preenchidos pelo cadastro; confira esses dados antes de continuar.', '#id_professor'),
            _passo('Confira a carga regular', 'O professor precisa estar com a carga horária regular completa (professores com RAT de ingresso externo têm a carga administrada pela DESUP no cadastro). Pedidos de RAT não completam a carga regular; sem ID funcional ou com carga incompleta, o envio é bloqueado.', ['#ratCarga', '#ratNome']),
            _passo('Informe horas e vigência', 'Informe a quantidade positiva de horas adicionais semanais e a data de início da vigência. O fim da vigência é opcional; quando informado, deve ser igual ou posterior ao início.', ['#id_horas_adicionais', '#ratForm']),
            _passo('Justifique e envie', 'Preencha a justificativa e clique em "Enviar solicitação". O pedido é registrado como Pendente para análise da DESUP.', '#id_justificativa'),
            _passo('Acompanhe a decisão', 'Consulte "Solicitações da unidade": Pendente aguarda análise; Aprovada autoriza as horas adicionais durante a vigência; Recusada exibe o motivo registrado pela DESUP. Esta tela não oferece cancelamento após o envio.', '#ratSolicitacoes'),
        ],
    },
    'dashboard_unidade': {
        'titulo': 'Dashboard da Unidade',
        'resumo': 'Página inicial da unidade, com identificação do vínculo, atalhos personalizados e visão geral dos professores vinculados.',
        'funcionalidades': [
            'Confirmar a unidade vinculada ao seu acesso.',
            'Abrir rapidamente as páginas mais usadas com atalhos pessoais.',
            'Consultar os professores vinculados à unidade, sua situação de carga horária e o detalhamento da alocação.',
        ],
        'passos': [
            _passo('Confira a unidade', 'Este cartão identifica a unidade vinculada ao seu usuário.', '.dash-hero'),
            _passo('Use os atalhos', 'Os atalhos levam diretamente às áreas que você usa com mais frequência.', '[aria-labelledby="atalhos-unidade-titulo"]'),
            _passo('Adicione atalhos', 'Clique em "Adicionar atalho", selecione as páginas desejadas e salve.',
                   '#modalAddAtalho > div', abrir='button[onclick="abrirAdicionarAtalho()"]', fechar='#modalAddAtalho'),
            _passo('Remova um atalho', 'Clique no ícone de remoção para retirar imediatamente um atalho apenas do seu painel.',
                   'button[title="Remover atalho"]',
                   requisito='Este passo aparece quando já existe algum atalho salvo.'),
            _passo('Consulte os professores', 'Na "Visão geral da unidade", busque por nome, ID funcional ou matrícula. Veja cargo, vínculo, situação (Sem alocação, Acima da CH, Alocado ou Parcial) e carga horária; clique na linha para expandir o detalhamento da alocação.',
                   ['input[placeholder^="Buscar"]', '.prof-table-panel', '.prof-list-shell']),
        ],
    },
    'core:equipe_diretiva_unidade': {
        'titulo': 'Equipe Diretiva e Coordenações',
        'resumo': 'Composição da equipe da unidade, ocupantes dos cargos, alertas de sala de aula, vigências e histórico encerrado.',
        'funcionalidades': [
            'Consultar a redução semanal total definida pela DESUP.',
            'Preencher vagas, atualizar dados, encerrar ocupações ou excluir cadastros indevidos da própria unidade.',
            'Identificar integrantes que também estão alocados em sala de aula.',
            'Pesquisar ocupações encerradas no histórico da unidade.',
        ],
        'passos': [
            _passo('Confira a redução', 'A redução semanal total da equipe é calculada com os valores definidos exclusivamente pela DESUP.',
                   '[title^="Redução total semanal"]'),
            _passo('Veja a composição', 'Cada cartão representa um cargo e informa se ele está preenchido ou vago, além do alerta "Em sala de aula" quando o ocupante também leciona.',
                   ['section[aria-label="Cargos da equipe diretiva e coordenações"]', 'main']),
            _passo('Abra um cargo', 'Clique no cargo para ver ocupantes, vigência, alerta detalhado de disciplinas em sala e os botões "Excluir cadastro indevido", "Encerrar" e "Atualizar".',
                   ['div[id^="modalDetalheUnidade"]' + _MODAL_ABERTO, 'section[aria-label="Cargos da equipe diretiva e coordenações"]'],
                   abrir='button[onclick^="abrirModal(\'modalDetalheUnidade"]', fechar='div[id^="modalDetalheUnidade"]',
                   requisito='Este passo aparece quando há cargos cadastrados pela DESUP.'),
            _passo('Preencha uma vaga', 'No detalhe do cargo, use "Preencher cargo" ou "Adicionar ocupante" e informe o docente, curso/turno (quando exigido) e vigência.',
                   ['div[id^="modalPreencherUnidade"]' + _MODAL_ABERTO, 'section[aria-label="Cargos da equipe diretiva e coordenações"]'],
                   abrir=['button[onclick^="abrirModal(\'modalDetalheUnidade"]', 'div[id^="modalDetalheUnidade"]:not(.hidden) button[onclick*="modalPreencherUnidade"]'],
                   fechar=['div[id^="modalPreencherUnidade"]', 'div[id^="modalDetalheUnidade"]'],
                   requisito='A ação aparece quando o cargo aceita um novo ocupante.'),
            _passo('Consulte o histórico', 'Busque por servidor, cargo ou curso para consultar as ocupações encerradas da equipe diretiva da unidade.',
                   ['#filtro-busca-historico', '#historico-equipe-unidade-container']),
        ],
    },
    'professors:professor_list': {
        'titulo': 'Professores',
        'resumo': 'Consulta dos professores vinculados à unidade e solicitação de novos cadastros ou cessões à DESUP.',
        'funcionalidades': [
            'Pesquisar professores vinculados à unidade e filtrar por carga horária e cargo.',
            'Consultar ID funcional, carga horária (ou RAT externo), cargo, vínculo empregatício e unidades.',
            'Solicitar à DESUP o cadastro de um professor novo ou a cessão de um professor de outra unidade.',
        ],
        'passos': [
            _passo('Pesquise', 'Digite nome, ID funcional, matrícula ou área de atuação para localizar um professor vinculado à unidade.', 'input[placeholder^="Nome, ID"]'),
            _passo('Refine com filtros', 'Use os filtros de Carga horária (CH) e Cargo para refinar a lista; "Limpar" remove os filtros aplicados.', 'form.filter-grid'),
            _passo('Leia a situação', 'A tabela mostra ID, nome (com selo "Readaptado" quando vigente), CH, cargo, vínculo empregatício e unidades. Para ver saldo de horas e detalhamento das alocações, consulte o Dashboard da Unidade.', 'table'),
            _passo('Solicite um cadastro', 'Use "Solicitar Cadastro de Professor" quando o docente ainda não existir no sistema; a DESUP receberá a solicitação para análise.',
                   'rota:professors:professor_solicitar_cadastro'),
            _passo('Solicite uma cessão', 'Use "Solicitar Professor de Outra Unidade" para pedir à DESUP a atuação de um professor já cadastrado em outra unidade.',
                   'rota:professors:professor_solicitar_cessao'),
        ],
    },
    'alloc_curricular': {
        'titulo': 'Alocação Curricular',
        'resumo': 'Distribuição dos professores nas disciplinas das matrizes vigentes da unidade, organizadas por matriz e turno.',
        'funcionalidades': [
            'Navegar pelos cartões de matrizes vigentes da unidade por turno e acompanhar o preenchimento.',
            'Filtrar disciplinas por período e por situação da alocação dentro da matriz.',
            'Definir o docente de cada disciplina ou registrar carência e não oferta.',
            'Acrescentar mais de um docente por disciplina com atualização automática das turmas e confirmar o envio.',
        ],
        'passos': [
            _passo('Confira a unidade', 'A alocação exibida pertence à unidade vinculada ao seu acesso. Durante uma janela fechada, o sistema bloqueia alterações e permite solicitar abertura à DESUP.', '.filter-grid'),
            _passo('Escolha a matriz e o turno', 'Cada cartão mostra turno, situação (Preenchida ou pendentes), componentes, horas e carga preenchida. Clique em um cartão para abrir as disciplinas.',
                   ['.ac-matrix-card', '#filterPeriodo', '.filter-grid'],
                   requisito='Você já está dentro de uma matriz; use "Voltar às matrizes" para trocar de matriz.'),
            _passo('Filtre na matriz', 'Use "Período" e "Situação da Alocação" (preenchidos, carência, cargo diretivo em sala, readaptado, não oferecido ou não informado) para localizar disciplinas.',
                   ['#filterPeriodo', '#filterSituacao', '.ac-matrix-card', '.filter-grid'],
                   requisito='Abra um cartão de matriz para usar os filtros de período e situação.'),
            _passo('Defina o docente', 'Campos vazios exibem "Não informado". Clique em "Docente" e digite para buscar; a escolha salva automaticamente (docentes readaptados não podem atuar em sala).',
                   ['.ac-dropdown:not(.hidden)', '.ac-docente', '.ac-matrix-card', 'table'], abrir='.ac-docente .ac-input-wrap', fechar='clicar:body',
                   requisito='Abra uma matriz vigente com disciplinas para alocar.'),
            _passo('Registre carência ou não oferta', 'No mesmo campo, escolha "Sem professor (carência)" (vermelho) ou "Não oferecido". A lixeira remove o docente e declara carência.',
                   ['.ac-dropdown:not(.hidden) .ac-fixed-options', '.ac-docente', '.ac-matrix-card', 'table'], abrir='.ac-docente .ac-input-wrap', fechar='clicar:body',
                   requisito='Abra uma matriz para registrar carência ou não oferta.'),
            _passo('Acrescente docentes e turmas', 'Use "Adicionar" para incluir outro docente ou carência; a coluna "Turmas" atualiza sozinha conforme as linhas (até 20). O botão "×" remove linhas extras.',
                   ['.ac-add', '.ac-turmas-valor', '.ac-matrix-card', 'table'],
                   requisito='Abra uma matriz para adicionar linhas de docente e turmas.'),
            _passo('Salve a alocação', 'Depois de revisar as linhas, clique em "Salvar Alocações" para registrar o envio à DESUP.',
                   ['#saveAllocBtn', '.ac-matrix-card', '.filter-grid'],
                   requisito='O botão fica disponível dentro de uma matriz durante uma janela de entrega aberta.'),
        ],
    },
    'extra_curricular:pendencia_list': {
        'titulo': 'Extracurriculares',
        'resumo': 'Pendências, rascunhos, justificativas enviadas (TCC, extensão, redução de CH, licença) e supervisão de estágio da unidade.',
        'funcionalidades': [
            'Alternar entre as abas Pendências, Rascunhos, Orientação de TCC, Extensão, Redução de CH, Licença e Supervisão de Estágio.',
            'Pesquisar docentes e filtrar os registros por semestre, status e tipo de justificativa.',
            'Criar justificativas em lote (com processo SEI opcional) e continuar rascunhos antes do envio.',
        ],
        'passos': [
            _passo('Navegue pelas abas', 'Use as abas para alternar entre Pendências, Rascunhos, Orientação de TCC, Extensão, Redução de CH, Licença e Supervisão de Estágio.', '.extra-tabs'),
            _passo('Pesquise nesta aba', 'A pesquisa consulta docente, ID, processo SEI, justificativa, status e valores de carga horária.',
                   '#search-extracurricular'),
            _passo('Use os filtros', 'Abra o modal "Filtros" para escolher semestre, status (Rascunho, Pendente, Finalizado, Parcial, Indeferido ou Sem registro) e tipo de justificativa.',
                   '#modalFiltrosExtracurriculares .extra-filter-modal-panel',
                   abrir='[data-extra-filter-open]', fechar='#modalFiltrosExtracurriculares'),
            _passo('Crie uma justificativa', 'Clique em "Registrar nova justificativa" para selecionar os docentes (os com pendência aparecem primeiro) e preencher TCC, extensão, redução de CH, licença ou estágio em lote.',
                   ['a.extra-action-new', '.extra-section-card']),
            _passo('Continue os rascunhos', 'Abra a aba "Rascunhos" para marcar docentes ainda não enviados e clicar em "Editar selecionados". Alterações respeitam a janela de entrega aberta.',
                   ['.extra-tab-card a[href*="aba=rascunhos"]', '.extra-tabs']),
            _passo('Acompanhe os envios', 'Nas abas Orientação de TCC, Extensão, Redução de CH e Licença, consulte os registros enviados e o status da análise da DESUP (clique no nome do docente para ver os itens).',
                   ['.extra-tab-card a[href*="aba=tcc"]', '.extra-tabs']),
        ],
    },
    'extra_curricular:supervisao_estagio': {
        'titulo': 'Supervisão de Estágio',
        'resumo': 'Cadastro das atividades de coordenação, supervisão e orientação de estágio da unidade.',
        'funcionalidades': [
            'Registrar o docente responsável, tipo de atuação, curso opcional, quantidade de supervisionados e dedicação semanal.',
            'Usar o semestre letivo preenchido automaticamente conforme a data atual.',
            'Editar ou encerrar atividades já registradas (a redução semanal de carga é definida pela DESUP).',
        ],
        'passos': [
            _passo('Navegue pelo módulo', 'As abas mantêm pendências, rascunhos, justificativas por tipo e supervisão de estágio dentro do mesmo módulo.', '.extra-tabs'),
            _passo('Registre uma atividade', 'Clique em "Registrar estágio / supervisão" para abrir o formulário. Se o docente também lecionar em sala, um alerta será exibido na lista.',
                   '#modalNovoEstagio .estagio-modal-panel', abrir='button[onclick="abrirModal(\'modalNovoEstagio\')"]', fechar='#modalNovoEstagio'),
            _passo('Confira o semestre', 'O semestre letivo é preenchido automaticamente conforme a data atual e a redução semanal é atribuída exclusivamente pela DESUP.',
                   ['#modalNovoEstagio input[name="semestre"]', '#modalNovoEstagio .estagio-modal-body'],
                   abrir='button[onclick="abrirModal(\'modalNovoEstagio\')"]', fechar='#modalNovoEstagio'),
            _passo('Gerencie os registros', 'Use "Editar" para atualizar os dados da atividade ou "Encerrar" quando ela deixar de vigorar.',
                   ['button[onclick^="abrirModal(\'modalEditarEstagio"]', '.extra-module'],
                   requisito='As ações aparecem depois que uma atividade é cadastrada.'),
        ],
    },
    'courses:matrix_list': {
        'titulo': 'Matrizes Curriculares',
        'resumo': 'Consulta das matrizes curriculares vigentes e históricas relacionadas aos cursos da unidade.',
        'funcionalidades': [
            'Pesquisar matrizes e filtrar por curso, situação (Vigentes ou Histórico) e turno.',
            'Consultar quantidade de componentes, carga horária total e status.',
            'Abrir a matriz para conferir disciplinas, períodos, créditos, HA e HR.',
        ],
        'passos': [
            _passo('Abra os filtros', 'Expanda "Filtros e pesquisa" para localizar uma matriz por texto, curso, status ou turno.',
                   ['#matrix-secondary-filters', '#matrix-filter-form'], abrir='#matrix-secondary-filters:not([open]) > summary',
                   fechar='clicar:#matrix-secondary-filters[open] > summary'),
            _passo('Consulte a lista', 'A tabela mostra curso, turno, código da matriz, quantidade de componentes, carga horária total e status (Vigente ou Histórico).', 'table'),
            _passo('Abra a matriz', 'Clique no curso, turno ou código da matriz para consultar a grade completa de componentes curriculares.',
                   ['table td[onclick]', 'table'], requisito='Aparece quando há matrizes publicadas para a unidade.'),
            _passo('Some componentes nos detalhes', 'Dentro da matriz selecionada, marque as caixas ao lado das disciplinas para somar créditos, HA e HR dos itens escolhidos.',
                   ['table td[onclick]', 'table'], requisito='Abra uma matriz da lista para usar a seleção de soma.'),
        ],
    },
}


def resolver_alvo(seletor):
    """Converte "rota:<nome>" no seletor do link correspondente; outros valores passam direto."""
    if not seletor.startswith('rota:'):
        return seletor
    from django.urls import NoReverseMatch, reverse

    try:
        return 'a[href^="%s"]' % reverse(seletor[len('rota:'):])
    except NoReverseMatch:
        return ''


def passos_resolvidos(conteudo):
    """Passos com os alvos "rota:" já convertidos em seletores (usado pelo context processor)."""
    resolvidos = []
    for passo in conteudo['passos']:
        alvo = [s for s in (resolver_alvo(item) for item in passo['alvo']) if s]
        resolvidos.append({**passo, 'alvo': alvo})
    return resolvidos


# ── Ajuda genérica ──────────────────────────────────────────────────────────
# Telas sem tutorial guiado próprio (formulários, detalhes, perfil etc.) também
# recebem o "?": um resumo do que a tela faz, com passos que não dependem de
# elementos específicos (o popup aparece centralizado). Telas com entrada em
# AJUDA_PAGINAS / AJUDA_PAGINAS_COORDENADOR continuam usando o tutorial guiado.

_AJUDA_TELAS = {
    'core:faq': ('FAQ', 'Perguntas frequentes sobre as funcionalidades do Harpia e acesso ao suporte técnico.'),
    'core:central_ajuda': ('Suporte', 'Envio de dúvidas e problemas à equipe de suporte técnico do Harpia (sem anexos e sem substituir solicitações administrativas).'),
    'profile': ('Meu perfil', 'Dados da sua conta em modo somente leitura e atalho para Configurações.'),
    'configuracoes': ('Configurações', 'Acesso à alteração de senha e, para perfis da DESUP, às preferências pessoais de notificações por e-mail por unidade.'),
    'password_change': ('Alterar senha', 'Troca da senha de acesso. Você receberá uma confirmação por e-mail.'),
    'desup_user_create': ('Criar usuário', 'Cadastro de uma nova conta. O usuário recebe um e-mail com o login e a senha padrão e deve trocá-la no primeiro acesso.'),
    'desup_user_password_reset': ('Confirmar redefinição de senha', 'Confirma a redefinição imediata para a senha padrão do sistema, exigindo troca no próximo acesso.'),
    'dashboard': ('Dashboard', 'Visão geral do sistema para o seu perfil.'),
    'core:unidade_create': ('Nova unidade', 'Cadastro de uma unidade de ensino com nome e sigla.'),
    'core:unidade_update': ('Editar unidade', 'Correção dos dados e da situação da unidade.'),
    'core:curso_list': ('Cursos da unidade', 'Cursos vinculados à unidade selecionada.'),
    'core:curso_create': ('Novo curso', 'Cadastro de um curso na unidade.'),
    'core:curso_update': ('Editar curso', 'Correção dos dados do curso.'),
    'core:curso_delete': ('Excluir curso', 'Confirmação para excluir um curso vinculado à unidade.'),
    'core:janela_create': ('Nova janela de entrega', 'Define o período em que as unidades podem registrar alocações e justificativas.'),
    'core:janela_update': ('Editar janela de entrega', 'Ajuste de período e situação da janela; selecionar "Aberto" na edição registra automaticamente o status "Reaberto".'),
    'core:janela_delete': ('Excluir janela de entrega', 'Confirmação para remover a janela de entrega.'),
    'core:cargo_diretivo_create': ('Novo cargo diretivo', 'Cadastro de cargo da equipe diretiva e da redução de carga associada.'),
    'core:cargo_diretivo_update': ('Editar cargo diretivo', 'Ajuste dos dados do cargo e da redução de carga.'),
    'core:cargo_diretivo_unidade_update': ('Editar cargo na unidade', 'Ajuste do cargo e da redução de carga padrão para esta unidade.'),
    'core:ocupacao_diretiva_create': ('Preencher cargo', 'Registro de quem ocupa o cargo diretivo e a vigência.'),
    'core:ocupacao_diretiva_update': ('Editar ocupação', 'Ajuste de ocupante, vigência e redução de carga.'),
    'core:ocupacao_diretiva_unidade_create': ('Preencher cargo', 'Registro de quem ocupa o cargo diretivo da unidade.'),
    'core:ocupacao_diretiva_unidade_update': ('Editar ocupação', 'Ajuste de ocupante, curso/turno, observações e vigência do cargo.'),
    'core:atividade_estagio_create': ('Nova atividade de estágio', 'Registro de orientação, supervisão ou coordenação de estágio.'),
    'core:atividade_estagio_update': ('Editar atividade de estágio', 'Ajuste dos dados da atividade de estágio.'),
    'core:limite_carga_create': ('Novo limite de carga', 'Definição de limite de carga para uma unidade.'),
    'core:limite_carga_update': ('Editar limite de carga', 'Ajuste do limite de carga de uma unidade.'),
    'core:readaptacao_create': ('Nova readaptação', 'Registro de readaptação de professor, que passa a ser impedido de atuar em sala de aula.'),
    'core:readaptacao_update': ('Editar readaptação', 'Ajuste do período e da justificativa administrativa de readaptação.'),
    'courses:matrix_create': ('Nova matriz curricular', 'Montagem de uma matriz com curso, código, turno, unidades e componentes curriculares (com opção de duplicar ou importar planilha).'),
    'courses:matrix_detail': ('Matriz curricular', 'Consulta dos componentes, carga horária, vigência e soma interativa de itens selecionados.'),
    'courses:matrix_update': ('Editar matriz curricular', 'Ajuste dos dados e dos componentes da matriz (disponível apenas para a DESUP em rascunhos ou matrizes vigentes).'),
    'courses:classgroup_list': ('Turmas', 'Turmas cadastradas.'),
    'courses:classgroup_create': ('Nova turma', 'Cadastro de turma.'),
    'courses:component_create': ('Novo componente', 'Cadastro de componente curricular no catálogo.'),
    'courses:component_import': ('Importar componentes', 'Importação de componentes curriculares a partir de arquivo.'),
    'courses:component_edit': ('Editar componente', 'Ajuste dos dados do componente curricular.'),
    'courses:component_delete': ('Excluir componente', 'Confirmação para excluir o componente curricular.'),
    'professors:professor_create': ('Novo professor', 'Cadastro de professor com dados básicos, cargo, vínculo empregatício, unidades, RAT de ingresso (quando aplicável) e área de atuação.'),
    'professors:professor_solicitar_cadastro': ('Solicitar cadastro de professor', 'Pedido à DESUP para cadastrar um professor novo ainda não existente no sistema.'),
    'professors:professor_solicitar_cessao': ('Solicitar professor de outra unidade', 'Pedido à DESUP de cessão de um professor vinculado a outra unidade.'),
    'professors:professor_detail': ('Detalhes do professor', 'Dados cadastrais, vínculos, cursos e resumo de cargas do professor.'),
    'professors:professor_update': ('Editar professor', 'Ajuste dos dados cadastrais, unidades, vínculos e RAT do professor.'),
    'professors:professor_delete': ('Excluir professor', 'Confirmação de exclusão do professor quando não há alocações ou vínculos protegidos.'),
    'extra_curricular:pendencia_create': ('Registrar nova justificativa', 'Lista os docentes da unidade no semestre — os com pendência aparecem primeiro — para selecionar e criar justificativas em lote.'),
    'extra_curricular:pendencia_lote': ('Justificativas em lote', 'Preenchimento em lote de TCC, Extensão, Redução de CH, Licença e Supervisão de Estágio, com processo SEI opcional, salvamento em rascunho ou envio à DESUP.'),
    'extra_curricular:pendencia_detail': ('Justificativa do docente', 'Itens de justificativa, processo SEI (opcional), status e parecer da DESUP para o docente.'),
    'extra_curricular:atividade_estagio_create': ('Nova atividade de estágio', 'Registro de coordenação, supervisão ou orientação de estágio.'),
    'extra_curricular:atividade_estagio_update': ('Editar atividade de estágio', 'Ajuste da atividade de estágio ou supervisão.'),
}


def ajuda_generica(view_name):
    """Ajuda resumida para telas sem tutorial guiado; sempre devolve um conteúdo."""
    titulo, resumo = _AJUDA_TELAS.get(view_name, (
        'Ajuda da página', 'Esta tela faz parte do fluxo do Harpia-DESUP.',
    ))
    return {
        'titulo': titulo,
        'resumo': resumo,
        'funcionalidades': [resumo],
        'passos': [
            _passo('Título da página', 'O título no topo indica onde você está. Use o menu lateral para trocar de área.', ['#topbar h1']),
            _passo('Preencha ou consulte', 'Use os campos e botões desta tela. Campos obrigatórios são validados antes de salvar e mensagens de erro indicam o que corrigir.', ['main form', 'main table', 'main']),
            _passo('Precisa de mais ajuda?', 'Abra o "?" das telas principais, no menu lateral, para ver o tutorial guiado de cada uma.', []),
        ],
    }
