"""Testes das regras puras (não precisam de banco): `python -m unittest apps.horarios.tests_regras`."""
import unittest

from apps.horarios import regras


def aula(key, comp, dia, ini, fim, docente=None, plano='A', cc=None, obrig=True, turno='M',
         sala='', tempo=None, nome=None):
    return {
        'key': key, 'plano': plano, 'componente': comp, 'cc': cc if cc is not None else comp,
        'nome': nome or f'Comp {comp}', 'obrigatorio': obrig, 'docente': docente,
        'docente_nome': f'Prof {docente}' if docente else None, 'dia': dia,
        'tempo': tempo if tempo is not None else int(ini // 10), 'turno': turno, 'ini': ini,
        'fim': fim, 'sala': sala, 'matriz': 'MC-X', 'periodo': '1º Período', 'turma': '',
    }


def comps(**previstos):
    return {int(k[1:]): {'nome': f'Comp {k[1:]}', 'previstos': v, 'obrigatorio': True,
                         'tem_docente': True} for k, v in previstos.items()}


class RegrasTests(unittest.TestCase):
    def codigos(self, conflitos):
        return sorted(c['codigo'] for c in conflitos)

    def test_duas_aulas_no_mesmo_horario_nao_sao_conflito_por_si_so(self):
        # optativas diferentes, docentes diferentes, mesma célula
        a = aula('1', 1, 2, 430, 480, docente=1, obrig=False)
        b = aula('2', 2, 2, 430, 480, docente=2, obrig=False)
        r = regras.avaliar([a, b], [], comps(c1=1, c2=1), {}, 'M')
        self.assertEqual(r, [])

    def test_obrigatorias_da_mesma_turma_no_mesmo_horario_e_conflito(self):
        a = aula('1', 1, 2, 430, 480, docente=1)
        b = aula('2', 2, 2, 430, 480, docente=2)
        r = regras.avaliar([a, b], [], comps(c1=1, c2=1), {}, 'M')
        self.assertEqual(self.codigos(r), ['choque_obrigatorias'])
        self.assertEqual(r[0]['nivel'], regras.IMPEDITIVO)

    def test_divisao_de_turma_mesmo_componente_dois_docentes_nao_conflita_e_conta_um_tempo(self):
        a = aula('1', 1, 2, 430, 480, docente=1)
        b = aula('2', 1, 2, 430, 480, docente=2)
        r = regras.avaliar([a, b], [], comps(c1=1), {}, 'M')
        self.assertEqual(r, [])
        self.assertEqual(regras.contar_tempos([a, b]), {1: 1})

    def test_mesmo_docente_em_dois_componentes_ao_mesmo_tempo(self):
        a = aula('1', 1, 2, 430, 480, docente=7, obrig=False)
        b = aula('2', 2, 2, 430, 480, docente=7, obrig=False)
        r = regras.avaliar([a, b], [], comps(c1=1, c2=1), {}, 'M')
        self.assertEqual(self.codigos(r), ['docente_simultaneo'])

    def test_sobreposicao_real_entre_turnos_e_matrizes_diferentes(self):
        # tempos com horários distintos, mas que se cruzam (07:10–08:00 x 07:40–08:30)
        a = aula('1', 1, 2, 430, 480, docente=7, plano='A')
        b = aula('2', 9, 2, 460, 510, docente=7, plano='B', cc=99)
        r = regras.avaliar([a], [b], comps(c1=1), {}, 'M')
        self.assertIn('docente_simultaneo', self.codigos(r))
        # sem cruzar (08:00 em ponto) não há conflito
        c = aula('3', 9, 2, 480, 530, docente=7, plano='B', cc=99)
        r2 = regras.avaliar([a], [c], comps(c1=1), {}, 'M')
        self.assertNotIn('docente_simultaneo', self.codigos(r2))

    def test_mesmo_componente_em_outra_matriz_e_so_alerta(self):
        a = aula('1', 1, 2, 430, 480, docente=7, plano='A', cc=50)
        b = aula('2', 8, 2, 430, 480, docente=7, plano='B', cc=50)
        r = regras.avaliar([a], [b], comps(c1=1), {}, 'M')
        self.assertEqual(self.codigos(r), ['aula_compartilhada'])
        self.assertEqual(r[0]['nivel'], regras.ALERTA)

    def test_indisponibilidade_do_docente(self):
        a = aula('1', 1, 2, 430, 480, docente=7)
        disp = {7: {(3, 'M'), (4, 'M')}}
        r = regras.avaliar([a], [], comps(c1=1), disp, 'M')
        self.assertIn('indisponibilidade', self.codigos(r))
        # sem cadastro de disponibilidade não há restrição
        self.assertNotIn('indisponibilidade', self.codigos(regras.avaliar([a], [], comps(c1=1), {}, 'M')))

    def test_turno_incompativel(self):
        a = aula('1', 1, 2, 800, 850, docente=7, turno='T')
        r = regras.avaliar([a], [], comps(c1=1), {}, 'M')
        self.assertIn('turno_incompativel', self.codigos(r))

    def test_sala_ocupada_entre_grades(self):
        a = aula('1', 1, 2, 430, 480, sala='Lab 1', plano='A')
        b = aula('2', 5, 2, 430, 480, sala='lab 1', plano='B', cc=77)
        r = regras.avaliar([a], [b], comps(c1=1), {}, 'M')
        self.assertIn('sala_ocupada', self.codigos(r))

    def test_carga_excedida_incompleta_e_final(self):
        a = aula('1', 1, 2, 430, 480, docente=1)
        b = aula('2', 1, 3, 430, 480, docente=1)
        r = regras.avaliar([a, b], [], comps(c1=1), {}, 'M')
        self.assertEqual(self.codigos(r), ['carga_excedida'])
        r2 = regras.avaliar([a], [], comps(c1=3), {}, 'M')
        self.assertEqual(r2[0]['codigo'], 'carga_incompleta')
        self.assertEqual(r2[0]['nivel'], regras.ALERTA)
        ok, c = regras.pode_finalizar([a], [], comps(c1=3), {}, 'M')
        self.assertFalse(ok)
        ok, c = regras.pode_finalizar([a], [], comps(c1=1), {}, 'M')
        self.assertTrue(ok, c)

    def test_resumo(self):
        a = aula('1', 1, 2, 430, 480, docente=1)
        info = comps(c1=4)
        r = regras.resumo([a], info, regras.avaliar([a], [], info, {}, 'M'))
        self.assertEqual((r['previstos'], r['distribuidos'], r['restantes'], r['percentual']),
                         (4, 1, 3, 25))
        self.assertFalse(r['completa'])

    def test_exemplo_matematica_basica_quatro_tempos(self):
        info = comps(c1=4)
        # quatro consecutivos
        seq = [aula(str(i), 1, 2, 430 + 50 * i, 480 + 50 * i, docente=1, tempo=i) for i in range(4)]
        self.assertTrue(regras.pode_finalizar(seq, [], info, {}, 'M')[0])
        # 2 + 1 + 1 em dias diferentes
        mix = [aula('a', 1, 2, 430, 480, docente=1, tempo=1), aula('b', 1, 2, 480, 530, docente=1, tempo=2),
               aula('c', 1, 3, 430, 480, docente=1, tempo=1), aula('d', 1, 5, 430, 480, docente=1, tempo=1)]
        self.assertTrue(regras.pode_finalizar(mix, [], info, {}, 'M')[0])

    def test_classificar_destinos_cores(self):
        info = comps(c1=2, c2=1)
        existente = aula('1', 2, 2, 430, 480, docente=2, tempo=1)       # obrigatória já na segunda/1º
        outra = aula('9', 9, 3, 430, 480, docente=7, plano='B', cc=99, tempo=1)   # docente 7 ocupado terça
        cand = {'componente': 1, 'cc': 1, 'nome': 'Comp 1', 'obrigatorio': True, 'docente': 7,
                'docente_nome': 'Prof 7', 'plano': 'A', 'matriz': 'MC-X', 'periodo': 'P', 'turma': ''}
        tempos = [{'id': 1, 'turno': 'M', 'ini': 430, 'fim': 480}, {'id': 2, 'turno': 'M', 'ini': 480, 'fim': 530}]
        disp = {7: {(2, 'M'), (3, 'M'), (4, 'M')}}                       # sem 5ª/6ª
        d = regras.classificar_destinos([existente], [outra], info, disp, 'M', cand, tempos, [2, 3, 4, 5])
        self.assertEqual(d['2-1']['cor'], 'vermelho')   # choque com obrigatória
        self.assertEqual(d['3-1']['cor'], 'vermelho')   # docente ocupado em outra matriz
        self.assertEqual(d['4-1']['cor'], 'verde')
        self.assertEqual(d['5-1']['cor'], 'cinza')      # docente indisponível
        self.assertEqual(d['2-2']['cor'], 'verde')


if __name__ == '__main__':
    unittest.main()
