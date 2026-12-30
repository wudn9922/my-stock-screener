"""Calculation-only EPS review, including the same update_index entry point used by financials.yml."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'atlas/scripts'))
import financial_basis_evidence as ev
import financial_basis_publication as pub
from financial_basis_review import update_index
from sec_client import SecClient

NOW = datetime(2026,12,23,tzinfo=timezone.utc)
END = '2024-12-31'
ACC0,ACC1 = '0000000123-25-000015','0000000123-26-000016'
EPS = ev.EPS
SH = ev.SH


def group(eps, income, shares, *, current=False):
    return {'cik':'0000000123','start':'2024-01-01','end':END,'filed':'2026-02-28' if current else '2025-02-28',
            'accession':ACC1 if current else ACC0, 'form':'10-K','currency':'USD',
            'values':{EPS:eps,'NetIncomeLoss':income,SH:shares}}


def apply(raw,refs,**kwargs):
    return ev.reconcile(raw,'annual',END,'USD',refs,'2026-12-23',**kwargs)


def statement(raw=(2,100000,50)):
    return {'symbol':'TEST','market':'US','currency':'USD','annual':{'end':[END], 'src':['sec'],
            'values':{k:[v] for k,v in zip(pub.INPUT,raw,strict=True)}},'quarterly':{'end':[],'values':{}}}


class ReconciliationTests(unittest.TestCase):
    def test_units_must_match_two_other_filed_fields_not_a_pretty_factor(self):
        raw = (2,100000,50)
        g = group(2,100000,50000)
        r = apply(raw,[g])
        self.assertEqual((r['reason'], r['comparisonEps'], r['evidence']['factor']),('share-unit',2,1000))
        self.assertLess(ev.gap(raw[0],r['comparisonEps']),2)
        self.assertEqual(apply((2,100,50000),[g])['reason'],'income-unit')
        self.assertIsNone(apply(raw,[]))
        self.assertIsNone(apply((-2,100000,50),[g]))
        self.assertIsNone(apply((2,99900,50),[g]))
        self.assertIsNone(apply(raw,[{**g,'currency':'TWD'}]))
        self.assertIsNone(apply(raw,[{**g,'filed':'2027-01-01'}]))
        self.assertIsNone(apply(raw,[{**g,'start':'2024-10-01'}]))
        self.assertIsNone(apply(raw,[{**g,'end':'2024-12-30'}]))

    def test_forward_reverse_and_no_double_split_or_unwitnessed_alternative(self):
        for factor in (5, .2):
            with self.subTest(factor=factor):
                old=group(10,1000,100)
                new=group(10/factor,1000,100*factor,current=True)
                args={'splits':[('2025-06-15',factor)]}
                raw=(10/factor,1000,100)
                proof=apply(raw,[old,new],**args)
                self.assertEqual(proof['reason'],'split')
                self.assertEqual(proof['evidence']['priorFiling']['accession'],ACC0)
                self.assertLess(ev.gap(raw[0],proof['comparisonEps']),2)
                self.assertIsNone(apply(raw,[new],**args))
                self.assertIsNone(apply(raw,[old,new],splits=[('2023-06-15',factor)]))
                self.assertIsNone(apply((10/factor,1000,100*factor),[old,new],**args))

    def test_adr_requires_same_accession_end_ratio_and_explicit_archived_eps_basis(self):
        raw=(10,100,100)
        g={**group(1,100,100),'depositaryRatios':[10]}
        proof=apply(raw,[g],ads_ratio=10)
        self.assertEqual(proof['reason'],'adr')
        self.assertEqual(proof['denominator'],10)
        self.assertLess(ev.gap(raw[0],proof['comparisonEps']),2)
        self.assertIsNone(apply(raw,[g]))
        self.assertIsNone(apply(raw,[group(1,100,100)],ads_ratio=10))
        self.assertIsNone(apply(raw,[{**g,'depositaryRatios':[5,10]}],ads_ratio=10))
        self.assertIsNone(apply((10,100,10),[g],ads_ratio=10))

    def test_real_gallagher_thousand_share_exhibit_not_a_thousandfold_eps_change(self):
        row=json.loads(pub.EXHIBITS.read_text())['receipts'][0]
        symbol,kind,end,raw,refs=row
        self.assertEqual((symbol,kind,end),('AJG','quarterly','2026-09-30'))
        result=ev.reconcile(raw,kind,end,'USD',refs,'2026-12-23')
        self.assertEqual(result['denominator'],259369000)
        self.assertAlmostEqual(result['comparisonEps'],1.5537708824107739)
        self.assertEqual(raw[0],1.55)
        self.assertIn('000162828026068263/',result['evidence']['filingUrl'])
        bad=[{**refs[0],'shareScale':1}]
        self.assertIsNone(ev.reconcile(raw,kind,end,'USD',bad,'2026-12-23'))

    def test_common_numerator_same_filing_not_consolidated_income_and_not_a_unit_error(self):
        raw=(.35,21848000,8566058)
        g=group(.35,21848000,8566058)
        g['values'][ev.COMMON[0]]=2968000
        self.assertEqual(apply(raw,[g])['reason'],'common-numerator')
        self.assertIsNone(apply((.35,31848000,8566058),[g]))
        self.assertIsNone(apply(raw,[g,{**g,'cik':'0000000999'}]))
        conflict={**g,'values':{**g['values'],ev.COMMON[0]:2990000}}
        self.assertIsNone(apply(raw,[g,conflict]))

    def test_xbrl_capture_never_mixes_filing_duration_or_ticker_and_never_refetches(self):
        g=group(2,100000,50000)
        point={k:g[k] for k in ('start','end','filed','form')}|{'accn':ACC0}
        facts={'cik':123,'facts':{'us-gaap':{
            t:{'units':{u:[{**point,'val':g['values'][t]}]}}
            for t,u in ((EPS,'USD/shares'),('NetIncomeLoss','USD'),(SH,'shares'))},
            'dei':{ev.ADS:{'units':{'pure':[{**point,'val':10}]}}}}}
        with TemporaryDirectory() as td:
            folder=Path(td); fin=folder/'financials';fin.mkdir(); staging=folder/'ephemeral'
            (fin/'TEST.json').write_text(json.dumps(statement()))
            mapping={'0':{'ticker':'TEST','cik_str':123}}
            client=SecClient('Test test@example.com')
            with patch.dict('os.environ',ATLAS_BASIS_FACTS_DIR=str(staging),ATLAS_FINANCIALS_DIR=str(fin)), \
                 patch.object(client,'get_json',side_effect=[mapping,facts]) as network:
                self.assertEqual(client.ticker_map()['TEST'],'0000000123')
                self.assertIs(client.company_facts(123),facts)
                self.assertEqual(network.call_count,2)  # the original map + facts request only
            (staging/'TEST.json').unlink()
            client.archive=Mock(**{'company_facts.return_value':facts})  # 整包下載檔裡已經有的公司，一樣要留下核對依據
            with patch.dict('os.environ',ATLAS_BASIS_FACTS_DIR=str(staging),ATLAS_FINANCIALS_DIR=str(fin)), \
                 patch.object(client,'get_json') as network:
                self.assertIs(client.company_facts(123),facts)
                network.assert_not_called()
            packet=json.loads((staging/'TEST.json').read_text())
            self.assertEqual(packet['groups'][0]['depositaryRatios'],[10])
            self.assertEqual(apply((2,100000,50),packet['groups'])['reason'],'share-unit')
            manual=deepcopy(facts)
            manual['facts']['us-gaap'][SH]['units']['shares'][0]['accn']=ACC1
            self.assertEqual(ev.groups(manual,'USD','2026-12-23'),[])
            manual=deepcopy(facts);v=manual['facts']['us-gaap'][SH]['units']['shares']; v.append({**v[0],'val':10000})
            self.assertEqual(ev.groups(manual,'USD','2026-12-23'),[])

    def test_health_entrypoint_distinguishes_total_from_verified_and_pending(self):
        from scripts.build_data_status import build
        with TemporaryDirectory() as td:
            h=Path(td)/'docs/report/financials'; h.mkdir(parents=True)
            basis={'checkedOn':'2026-12-23','counts':{'annual':{'epsRatioReview':879,'heldForComparison':31}},
                   'reconciliation':{'annual':{'flagged':879,'reconciled':101,'pending':778}}}
            for valid in (True,False):
                if not valid:
                    basis['reconciliation']['annual']['pending']=1000
                (h/'index.json').write_text(json.dumps({'version':1,'financialBasisDiagnostics':basis}))
                result=build(Path(td),NOW)
                words=next(r['reason'] for r in result['sources'] if r['id']=='financial-basis-review')
                self.assertIn('879 筆',words)
                self.assertEqual('尚有 778 筆待核對' in words,valid)
                self.assertNotIn('尚有 1,000 筆',words)

    def test_publish_entrypoint_reports_all_and_display_index_only_pending_idempotent(self):
        with TemporaryDirectory() as td:
            report=Path(td); fin=report/'financials';fin.mkdir();stage=report/'staged';stage.mkdir()
            (fin/'index.json').write_text(json.dumps({'version':1,'items':{'TEST':{},'OPEN':{}}}))
            form=fin/'TEST.json'; form.write_text(json.dumps(statement()))
            other=fin/'OPEN.json'; other.write_text(json.dumps({**statement(),'symbol':'OPEN'}))
            original={p:p.read_bytes() for p in (form,other)}
            (stage/'TEST.json').write_text(json.dumps({'symbol':'TEST','cik':'0000000123','groups':[group(2,100000,50000)]}))
            with patch.dict('os.environ',ATLAS_BASIS_FACTS_DIR=str(stage),ATLAS_REPORT_DIR=str(report)):
                update_index(fin,NOW)
                a=(report/pub.DETAIL).read_bytes(); b=(report/pub.SYMBOLS).read_bytes()
                (stage/'TEST.json').unlink()
                update_index(fin,NOW)
                self.assertEqual(a,(report/pub.DETAIL).read_bytes())
                self.assertEqual(b,(report/pub.SYMBOLS).read_bytes())
                self.assertEqual(json.loads(a)['counts']['annual'],{'flagged':2,'reconciled':1,'pending':1})
                self.assertEqual(json.loads(b)['symbols'],{'OPEN':{'count':1,'latest':END}})
                self.assertEqual(original,{p:p.read_bytes() for p in original})
                new=statement((2,100100,50)); form.write_text(json.dumps(new))
                update_index(fin,NOW)
                self.assertEqual(json.loads((report/pub.DETAIL).read_text())['counts']['annual']['pending'],2)
                other.unlink()
                with self.assertRaisesRegex(ValueError,'Incomplete'):
                    update_index(fin,NOW)
