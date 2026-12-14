(() => {
    const form = document.getElementById('relatorio');
    if (!form) return;
    const etapas = [...form.querySelectorAll('[data-etapa]')];
    const passos = [...form.querySelectorAll('.report-steps li')];
    const unidades = [...form.querySelectorAll('[name=unidades]')];
    const blocos = [...form.querySelectorAll('[name=blocos]')];
    const busca = form.querySelector('#buscar-unidade');
    const todas = form.querySelector('#todas-unidades');
    const baixar = form.querySelector('#baixar');
    const status = form.querySelector('#relatorio-status');
    const semestre = form.elements.semestre;
    const normalizar = texto => texto.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
    const marcadas = campos => campos.filter(campo => campo.checked);
    let etapa = 0;
    let gerando = false;

    function atualizar() {
        const termo = normalizar(busca.value);
        const visiveis = unidades.filter(campo => {
            const linha = campo.closest('label');
            linha.hidden = !normalizar(linha.querySelector('span').textContent).includes(termo);
            return !linha.hidden;
        });
        const visiveisMarcadas = marcadas(visiveis).length;
        todas.checked = visiveis.length > 0 && visiveisMarcadas === visiveis.length;
        todas.indeterminate = visiveisMarcadas > 0 && !todas.checked;
        todas.disabled = !visiveis.length;
        todas.nextElementSibling.textContent = termo ? 'Selecionar resultados' : 'Selecionar todas';
        form.querySelector('#sem-resultados').hidden = !termo || visiveis.length > 0;
        const selecionadas = marcadas(unidades);
        const informacoes = marcadas(blocos);
        form.querySelector('#total-unidades').textContent = selecionadas.length === 1
            ? '1 unidade selecionada' : selecionadas.length + ' unidades selecionadas';
        etapas[0].querySelector('[data-avancar]').disabled = !selecionadas.length;
        etapas[1].querySelector('[data-avancar]').disabled = !informacoes.length;
        const siglas = selecionadas.map(c => c.closest('label').querySelector('b').textContent);
        form.querySelector('#resumo-unidades').textContent = [semestre.value, ...siglas].join(' · ');
        form.querySelector('#resumo-blocos').textContent = informacoes.map(c => c.closest('label').querySelector('b').textContent).join(' · ');
        baixar.querySelector('span').textContent = gerando ? 'Gerando arquivo…'
            : (form.elements.formato.value === 'pdf' ? 'Baixar PDF' : 'Baixar planilha');
    }

    function mostrar(nova, focar = true) {
        etapa = nova;
        etapas.forEach((painel, i) => { painel.hidden = etapa !== i; });
        passos.forEach((passo, i) => {
            passo.classList.toggle('done', i < etapa);
            if (i === etapa) passo.setAttribute('aria-current', 'step');
            else passo.removeAttribute('aria-current');
            passo.querySelector('span').textContent = i < etapa ? '✓' : String(i + 1);
        });
        status.textContent = '';
        atualizar();
        if (focar) etapas[etapa].querySelector('h3').focus();
    }

    function semestreValido() {
        semestre.setCustomValidity(semestre.value > form.dataset.atual && semestre.validity.patternMismatch === false
            ? 'Escolha o semestre atual ou um semestre anterior.' : '');
        return semestre.reportValidity();
    }

    form.querySelectorAll('[data-js]').forEach(el => { el.hidden = false; });
    form.addEventListener('input', () => { semestre.setCustomValidity(''); atualizar(); });
    todas.addEventListener('change', () => {
        unidades.filter(c => !c.closest('label').hidden).forEach(c => { c.checked = todas.checked; });
        atualizar();
    });
    // O evento input da caixa-mestra antecede change. Atualize as linhas primeiro.
    todas.addEventListener('input', evento => evento.stopPropagation());
    form.addEventListener('click', evento => {
        const botao = evento.target.closest('button');
        if (!botao || gerando) return;
        if (botao.hasAttribute('data-avancar') && (etapa !== 0 || semestreValido())) mostrar(etapa + 1);
        if (botao.hasAttribute('data-voltar')) mostrar(etapa - 1);
        if (botao.hasAttribute('data-editar')) mostrar(Number(botao.dataset.editar));
    });
    form.addEventListener('submit', async evento => {
        if (gerando) {
            evento.preventDefault();
            return;
        }
        if (etapa < 2) {
            evento.preventDefault();
            const avancar = etapas[etapa].querySelector('[data-avancar]');
            if (!avancar.disabled) avancar.click();
            return;
        }
        if (evento.submitter?.value === 'imprimir') return;
        evento.preventDefault();
        const dados = new FormData(form);
        gerando = true;
        etapas[2].setAttribute('aria-busy', 'true');
        etapas[2].querySelectorAll('button, input').forEach(el => { el.disabled = true; });
        status.textContent = '';
        status.classList.remove('erro');
        atualizar();
        try {
            const resposta = await fetch(form.action, {method: 'POST', body: dados, headers: {Accept: 'application/json'}});
            if (!resposta.ok || !resposta.headers.get('Content-Disposition')?.startsWith('attachment;')) {
                if (resposta.headers.get('Content-Type')?.includes('application/json')) throw new Error((await resposta.json()).erro);
                throw new Error('Não foi possível gerar o arquivo. Confira sua sessão e tente novamente.');
            }
            const url = URL.createObjectURL(await resposta.blob());
            const link = document.createElement('a');
            link.href = url;
            link.download = 'relatorio-desup-' + dados.get('semestre') + '.' + dados.get('formato');
            document.body.append(link);
            link.click();
            link.remove();
            window.setTimeout(() => URL.revokeObjectURL(url), 60000);
            status.textContent = 'Download iniciado.';
        } catch (erro) {
            status.classList.add('erro');
            status.textContent = erro instanceof TypeError ? 'Falha na conexão. Tente baixar o arquivo novamente.' : erro.message;
        } finally {
            gerando = false;
            etapas[2].removeAttribute('aria-busy');
            etapas[2].querySelectorAll('button, input').forEach(el => { el.disabled = false; });
            atualizar();
        }
    });
    mostrar(0, false);
})();
