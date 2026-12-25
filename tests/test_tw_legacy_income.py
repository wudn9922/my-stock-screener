import json
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'atlas/scripts'))
import backfill_tw_legacy_income as mod

NAMES = {'2330.TW': '台積電', '2882.TW': '國泰金'}
def page(m='sii', y=2012, q=4, *, duplicate=False, close=True, unit='新台幣仟元'):
    def table(cols, vals):
        return '<table><tr>' + ''.join('<th>' + v + '</th>' for v in cols) + '</tr>' + ''.join(
            '<tr>' + ''.join('<td>' + str(v) + '</td>' for v in row) + '</tr>' for row in vals) + '</table>'
    first = ['2330', '台積電', '200', '40', '4.2']
    other = [[str(i),str(i),'200','40','4.2'] for i in range(3100,3310)]
    meta = (f'<input type="hidden" name="progName" value="t51sb08"><input type="hidden" name="Market" value="{m}">'
            f'<input type="hidden" name="Q1V" value="{y-1911}{q:02}">')
    return ('<html>' + meta + '<h2>' + mod.VENUES[m][1] + f'公司{y-1911}年度第{"一二三四"[q-1]}季資料</h2>' +
            f'單位：{unit}' + table(['公司代號','公司名稱','營業收入','本期淨利（淨損）','基本每股盈餘'],
                [first, *other, *([first[:-1] + ['9']] if duplicate else [])]) +
            table(['公司代號','公司名稱','淨收益','合併總損益','合併總損益歸屬予母公司股東','基本每股盈餘(元)'],
                [['2882','國泰金','70','43','30','-0.2']]) + ('</html>' if close else '')).encode()


def quarter_data(code='2330', q=2, *, eps=0.24, rev=100000, ni=20000):
    date = f'2012-{("03-31","06-30","09-30","12-31")[q-1]}'
    rows = [{'date':date,'stock_id':code,'type':t,'origin_name':n,'value':v} for t,n,v in
            [('Revenue','營業收入',rev),('NetIncome','本期淨利(淨損)',ni),('EPS','基本每股盈餘',eps)]]
    return json.dumps({'status':200,'msg':'success','data':rows}).encode()


class LegacyTest(unittest.TestCase):
    def test_real_table_contract_units_sector_and_exact_identity(self):
        d = mod.mops_rows(page(), 'sii', 2012, 4, NAMES)
        self.assertEqual(d['2330.TW'], {'scope':'individual','incomeLabel':'本期淨利(淨損)','revenueLabel':'營業收入',
                                          'revenue':200000,'netIncome':40000,'epsBasic':4.2})
        self.assertEqual(d['2882.TW']['netIncome'],30000)  # not the 43,000 group total
        self.assertEqual(d['2882.TW']['epsBasic'],-0.2)
        self.assertEqual(d['2882.TW']['scope'],'consolidated-parent')
        self.assertNotIn('2330.TW',mod.mops_rows(page(), 'sii', 2012, 4, {**NAMES,'2330.TW':'另一家公司'}))
        missing = page().decode().replace('<td>4.2</td>','<td>--</td>').encode()
        self.assertIsNone(mod.mops_rows(missing,'sii',2012,4,NAMES)['2330.TW']['epsBasic'])

    def test_reject_wrong_or_incomplete_delivery(self):
        for b in (page().replace(b't51sb08',b't163sb04'),page('otc'),page(q=1),page(y=2011),page(unit='美元'),page(duplicate=True),page(close=False)):
            with self.subTest(b=b[:90]), self.assertRaises((ValueError,mod.tw.MopsTransportError)):
                mod.mops_rows(b,'sii',2012,4,NAMES)

    def test_single_quarter_eps_copied_only_with_matching_money_and_scope(self):
        snapshot = mod.mops_rows(page(),'sii',2012,4,NAMES)['2330.TW']
        ytd = {'2012Q1':{**snapshot,'revenue':100000,'netIncome':20000},'2012Q2':snapshot}
        result = mod.matched_quarters(quarter_data(), '2330.TW', ytd)
        self.assertEqual(result['2012Q2']['epsBasic'],0.24)  # not YTD subtraction (both are 4.2)
        self.assertEqual(mod.matched_quarters(quarter_data(rev=120000),'2330.TW',ytd),{})
        self.assertEqual(mod.matched_quarters(quarter_data(),'2330.TW',{'2012Q2':snapshot}),{})
        self.assertEqual(mod.matched_quarters(quarter_data(),'2330.TW',
            {**ytd,'2012Q1':{**ytd['2012Q1'],'scope':'consolidated-parent'}}),{})
        with self.assertRaises(ValueError):
            mod.matched_quarters(quarter_data(code='1234'),'2330.TW',ytd)
        doc=json.loads(quarter_data()); doc['data'].pop()
        self.assertIsNone(mod.matched_quarters(json.dumps(doc),'2330.TW',ytd)['2012Q2']['epsBasic'])

    def test_table_quotas_no_overwrite_and_resume_at_next_period(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); r=root/'docs/report'; r.mkdir(parents=True)
            (r/'universe.json').write_text(json.dumps({'fields':['symbol','name'],'markets':{'TW':{'rows':list(NAMES.items())}}}))
            original=r/'financials/2330.TW.json'; original.parent.mkdir(); original.write_bytes(b'IFRS BYTES')
            dates=lambda i: datetime(2026,12,i,4,tzinfo=mod.TAIPEI)
            calls=[]
            def fetch(req):
                args=mod.urllib.parse.parse_qs(req.data.decode())
                market=args['TYPEK'][0];year=int(args['year'][0])+1911;q=int(args['season'][0])
                calls.append((market,year,q))
                if market=='otc':
                    raise OSError('simulated failure')
                return page(market,year,q)
            mod.run(root,dates(10),fetch)
            mod.run(root,dates(10),fetch)
            self.assertEqual(calls,[('sii',2011,4)])
            side=r/'tw-legacy-income/2330.TW.json'
            old=side.read_bytes(); self.assertEqual(mod.load(side)['basis'],'ROC_GAAP')
            mod.run(root,dates(11),fetch);mod.run(root,dates(11),fetch)
            self.assertEqual(side.read_bytes(),old)
            mod.run(root,dates(12),fetch)
            self.assertEqual(calls,[('sii',2011,4),('otc',2011,4),('sii',2012,4)])
            self.assertEqual(set(mod.load(side)['filedYtd']),{'2011Q4','2012Q4'})
            with self.assertRaises(ValueError):
                mod.append(side.parent,'2330.TW','台積電','filedYtd',{'2011Q4':{'epsBasic':0}})
            self.assertEqual(mod.load(side)['filedYtd']['2011Q4']['epsBasic'],4.2)
            self.assertEqual(original.read_bytes(), b'IFRS BYTES')
            self.assertFalse((r/'growth.json').exists())

    def test_finmind_quota_persisted_fail_closed_and_non_tw_ignored(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);r=root/'docs/report';r.mkdir(parents=True)
            symbols={f'{n}.TW':str(n) for n in range(2000,2008)}
            data={'fields':['name','symbol'],'markets':{'TW':{'rows':[[n,s] for s,n in symbols.items()]+[['某公司-KY','3022.TW']]},
                                                        'US':{'rows':[['Other','AAPL']]}}}
            (r/'universe.json').write_text(json.dumps(data));self.assertEqual(mod.roster(data),symbols)
            dir_=r/'tw-legacy-income';statefile=root/'.cache/tw-legacy-income-progress.json'
            s=mod.state_from(statefile,dir_);s['done']={'%s:%dQ%d'%t:1 for t in mod.TABLES};mod.write_atomic(statefile,s)
            dto=mod.mops_rows(page(),'sii',2012,4,NAMES)['2330.TW']
            for sym,name in symbols.items():mod.append(dir_,sym,name,'filedYtd',{'2012Q2':dto})
            calls=[]
            def fm(req):
                calls.append(req.full_url);return b'{"status":200,"msg":"success","data":[]}'
            day=datetime(2026,12,1,5,tzinfo=mod.TAIPEI)
            for _ in range(2):mod.run(root,day,fm,lambda _:None)
            self.assertEqual(len(calls),mod.DAILY['finmind'])
            self.assertTrue(all('data_id=' in u and 'token=' not in u for u in calls))
            statefile.unlink()
            with self.assertRaises(ValueError):mod.run(root,day,fm,lambda _:None)
