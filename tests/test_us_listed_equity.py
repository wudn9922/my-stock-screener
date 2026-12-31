"""Listed class evidence exercises the public full-universe collector (no network)."""
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import audit_us_roster as audit, build_universe_full as build, us_listed_equity as eq
from scripts import universe_sources as directory, collect_us_listed_classes as collector
from scripts.build_data_status import SOURCES, evaluate

TODAY = '2026-12-31'
NASDAQ = 'Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\n'
OTHER = 'ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n'
FOOT = 'File Creation Time: 1231202606:00|||||||'
COMMON = 'Common Stock, par value $0.001 per share'
ARCC = 'Ares Capital Corporation - Closed End Fund'
ITUB = 'Itau Unibanco Banco Holding SA American Depositary Shares (Each repstg 500 Preferred shares)'
CIK = '0001287750'
ACC = '0001628280-26-067383'
PROOF = {'cik': CIK, 'form': '10-Q', 'fileNumber': '814-00663', 'document': 'arcc-20260930.htm',
         'accession': ACC, 'filed': '2026-10-27'}
FOREIGN = {**PROOF, 'form': '20-F', 'fileNumber': '001-15106'}


def table(rows):
    return '<table>' + ''.join('<tr>' + ''.join('<td>'+escape(c)+'</td>' for c in r) + '</tr>' for r in rows) + '</table>'


def cover(form, *securities):
    meta = [('Document Type', form), ('Entity Central Index Key', CIK)]
    rows = [r for sym, name, exchange in securities for r in
            [(name+' [Member]', ''), ('Title of 12(b) Security', name), ('Trading Symbol', sym), ('Security Exchange Name', exchange)]]
    return table(meta + rows)


def sub(symbol='ARCC', *, form='10-Q', number='814-00663'):
    return {'cik': CIK, 'tickers':[symbol], 'exchanges':['Nasdaq'], 'filings': {'recent':{
        'form':[form], 'fileNumber':[number], 'filingDate':['2026-10-27'], 'accessionNumber':[ACC],
        'primaryDocument':['arcc-20260930.htm']}}}


def listed_symbols():
    nasdaq = NASDAQ + 'ARCC|'+ARCC+'|Q|N|N|100|N|N\nOXLC|Oxford Lane Capital Corp. - Closed End Fund|Q|N|N|100|N|N\n'
    for s, title in [('GOOGM','Alphabet Inc. - Depositary Shares representing Mandatory Convertible Preferred Stock'),
                     ('GOOGN','Alphabet Inc. - Depositary Shares representing Mandatory Convertible Preferred Stock'),
                     ('SMCIP','Super Micro Computer, Inc. - Depositary Shares, Series A Preferred'),
                     ('WRT','Example Warrants'),('ACQ','Investment Acquisition Corp. Units')]:
        nasdaq += f'{s}|{title}|Q|N|N|100|N|N\n'
    other = OTHER + f'ITUB|{ITUB}|N|ITUB|N|100|N|ITUB\nSONN|Southern Company (The) Corporate Units|N|SONN|N|100|N|SONN\n'
    for s in ('BCAT','ECAT','BST','EXG'):
        other += f'{s}|Testing {s} Common Shares of Beneficial Interest|N|{s}|N|100|N|{s}\n'
    return nasdaq+FOOT, other+FOOT


class ListedEquityTest(TestCase):
    def test_periodic_identity_and_election_not_issuer_sic_alone(self):
        self.assertEqual(eq.periodic(sub(), CIK,'ARCC','NASDAQ','bdc',TODAY), PROOF)
        self.assertIsNone(eq.periodic(sub(), CIK,'OTHER','NASDAQ','bdc',TODAY))
        self.assertIsNone(eq.periodic(sub(form='N-CSR'), CIK,'ARCC','NASDAQ','bdc',TODAY))
        changed = sub()
        for k, v in {'form':'N-54C','fileNumber':'814-00663','filingDate':'2026-12-01',
                     'accessionNumber':ACC,'primaryDocument':'w.htm'}.items():
            changed['filings']['recent'][k].insert(0,v)
        self.assertIsNone(eq.periodic(changed, CIK,'ARCC','NASDAQ','bdc',TODAY))
        self.assertIsNone(eq.periodic(sub(), CIK,'ARCC','NASDAQ','bdc','2027-12-01'))

    def test_cik_class_and_exchange_all_required(self):
        c = cover('10-Q', ('ARCC',COMMON,'NASDAQ'), ('ARCCL','6.00% Notes due 2026','NASDAQ'))
        self.assertEqual(eq.class_title(c, PROOF,'ARCC','NASDAQ','bdc'), COMMON)
        for s,e in [('ARCCL','NASDAQ'),('ARCC','NYSE'),('ARCCA','NASDAQ')]:
            self.assertIsNone(eq.class_title(c,PROOF,s,e,'bdc'))
        self.assertIsNone(eq.class_title(c,{**PROOF,'cik':'0000000012'},'ARCC','NASDAQ','bdc'))
        c = cover('10-Q',('ARCC', COMMON,'NASDAQ'),('ARCC','Another class','NASDAQ'))
        self.assertIsNone(eq.class_title(c,PROOF,'ARCC','NASDAQ','bdc'))
        # Different 001- registrant may be a normal operating issuer: don't equate periodic filing with BDC.
        ocsl = {**PROOF, 'fileNumber':'1-33901'}
        self.assertIsNone(eq.class_title(cover('10-Q',('OCSL',COMMON,'NASDAQ')),ocsl,'OCSL','NASDAQ','bdc'))
        statement = 'We are a closed-end investment company that has elected to be regulated as a Business Development Company under the Investment Company Act.'
        self.assertEqual(eq.class_title(cover('10-Q',('OCSL',COMMON,'NASDAQ')),ocsl,'OCSL','NASDAQ','bdc',primary_html=statement),COMMON)

    def test_ixbrl_does_not_cross_classes_or_accept_hidden_security(self):
        def tag(name, context, val):
            return f'<ix:nonNumeric name="dei:{name}" contextRef="{context}">{val}</ix:nonNumeric>'
        h = '<ix:hidden>'+tag('EntityCentralIndexKey','doc',CIK)+'</ix:hidden>'+tag('DocumentType','doc','10-Q')
        c = tag('Security12bTitle','common',COMMON)+tag('TradingSymbol','common','ARCC')+tag('SecurityExchangeName','common','NASDAQ')
        self.assertEqual(eq.class_title(h+c,PROOF,'ARCC','NASDAQ','bdc'),COMMON)
        self.assertIsNone(eq.class_title(h+c.replace('TradingSymbol" contextRef="common','TradingSymbol" contextRef="debt'),
                                         PROOF,'ARCC','NASDAQ','bdc'))
        self.assertIsNone(eq.class_title(h+'<ix:hidden>'+c+'</ix:hidden>',PROOF,'ARCC','NASDAQ','bdc'))

    def test_equity_ads_and_mixed_units(self):
        title = 'American Depositary Shares (as evidenced by American Depositary Receipts), each representing one Preferred Share'
        self.assertEqual(eq.class_title(cover('20-F',('ITUB',title,'NYSE')),FOREIGN,'ITUB','NYSE','preferred-ads'),title)
        generic = cover('20-F',('CIB','American Depositary Shares','NYSE'))
        self.assertEqual(eq.class_title(generic,FOREIGN,'CIB','NYSE','preferred-ads',
            primary_html='American Depositary Receipts, each representing four Preferred Shares.'),'American Depositary Shares')
        self.assertIsNone(eq.class_title(generic,FOREIGN,'CIB','NYSE','preferred-ads',
            primary_html='Each ADS represents four Preferred Shares. Each ADS represents two ordinary shares.'))
        unit = ('American Depositary Shares, each representing one unit (or a right to receive one unit) which is composed of '
                '1 common share, no par value, and 1 preferred share, no par value, of the company')
        c = cover('20-F',('BSBR',unit,'NYSE'))
        self.assertEqual(eq.class_title(c,FOREIGN,'BSBR','NYSE','equity-unit-ads'), unit)
        self.assertIsNone(eq.class_title(c.replace('of the company','and a warrant'),FOREIGN,'BSBR','NYSE','equity-unit-ads'))

    def test_paired_ads_must_be_same_cover_row_exchange_and_unambiguous(self):
        generic = cover('20-F',('PBR','American Depositary Shares','NYSE'))
        hdr = [('Title of each class', 'Trading Symbols', 'Name of each exchange on which registered')]
        pref = 'Petrobras American Depositary Shares, each representing two Preferred Shares'
        common = 'Petrobras American Depositary Shares, each representing two Common Shares'
        prim = table(hdr + [(pref,'PBR/PBRA','New York Stock Exchange'),(common,'PBR/PBRA','New York Stock Exchange')])
        self.assertEqual(eq.class_title(generic,FOREIGN,'PBR-A','NYSE','preferred-ads',primary_html=prim), pref)
        self.assertIsNone(eq.class_title(generic,FOREIGN,'PBR-B','NYSE','preferred-ads',primary_html=prim))
        self.assertIsNone(eq.class_title(generic,FOREIGN,'PBR-A','NYSE','preferred-ads',primary_html=table(hdr)+table([(pref,'PBR/PBRA','NYSE')])))

    def test_live_directory_eligibility_and_controls(self):
        nasdaq,other=listed_symbols()
        sources=directory.listed_class_candidates(nasdaq,other,TODAY)
        self.assertEqual(set(sources),{'ARCC','OXLC','ITUB','BCAT','ECAT','BST','EXG'})
        self.assertFalse(directory.listed_class_candidates(nasdaq,other,'2027-01-11'))
        p={'ARCC':{'name':ARCC,'exchange':'NASDAQ','title':COMMON},'ITUB':{'name':ITUB,'exchange':'NYSE','title':'American Depositary Shares'}}
        self.assertEqual(set(directory.parse_us_listed(nasdaq,other,today=TODAY,proved_classes=p)), {'ARCC','ITUB'})
        self.assertNotIn('ARCC',directory.parse_us_listed(nasdaq.replace('|N|N|100|N|N','|N|N|100|Y|N'),other,today=TODAY,proved_classes=p))
        self.assertNotIn('ARCC',directory.parse_us_listed(nasdaq,other,today=TODAY,proved_classes=p,sec_blank_checks={'ARCC':{'name':'Ares'}}))

    def test_sec_requests_are_bounded_and_resumable_and_stop_on_refusal(self):
        cand={'ARCC':(ARCC,'NASDAQ','bdc')}; calls=[]
        def get(url, cap, deadline):
            calls.append(url)
            if url == eq.MAPPING: return json.dumps({'fields':['cik','ticker','exchange'],'data':[[1287750,'ARCC','Nasdaq']]}).encode()
            if '/submissions/' in url: return json.dumps(sub()).encode()
            return cover('10-Q',('ARCC',COMMON,'NASDAQ')).encode()
        state={}
        proof=eq.resolve(cand,TODAY,state,get)
        self.assertEqual(proof['ARCC']['accession'],ACC)
        self.assertEqual(len(calls),3)
        self.assertEqual(eq.resolve(cand,TODAY,state,get),proof)
        self.assertEqual(len(calls),3)
        failures=[]
        def denied(url,*_):
            failures.append(url)
            raise HTTPError(url,403,'denied',{},None)
        self.assertEqual(eq.resolve(cand,'2027-02-20',state,denied),{})
        self.assertEqual(len(failures),1)
        self.assertEqual(eq.resolve({'ARCC':('New Issuer - Closed End Fund','NASDAQ','bdc')},TODAY,state,None),{})
        self.assertFalse(eq.mapped({'fields':['ticker','cik','exchange'],'data':[['X',11,'Nasdaq'],['X',12,'NYSE']]}))

    def test_proven_stock_is_renewed_before_it_lapses_among_hundreds_of_funds(self):
        from datetime import date, timedelta
        cand={'ARCC':(ARCC,'NASDAQ','bdc')}
        cand.update({f'F{n:03}':(f'Testing {n} Income Fund Common Shares of Beneficial Interest','NYSE','bdc') for n in range(400)})
        def get(url, cap, deadline):
            if url == eq.MAPPING: return json.dumps({'fields':['cik','ticker','exchange'],'data':[[1287750,'ARCC','Nasdaq']]}).encode()
            if '/submissions/' in url: return json.dumps(sub()).encode()
            return cover('10-Q',('ARCC',COMMON,'NASDAQ')).encode()
        state, listed, reviewed = {}, [], set()
        for offset in range(110):
            day=date(2026,12,31)+timedelta(days=offset)
            if day.weekday()<5:
                proofs=eq.resolve(cand,day.isoformat(),state,get)
                listed.append('ARCC' in proofs)
                reviewed.update(s for s,r in state['classes'].items() if r.get('checked'))
        self.assertTrue(all(listed)) # the first night, then without a gap
        self.assertEqual(len(reviewed),401) # renewal never starves the rest

    def test_matured_note_does_not_withdraw_the_listed_stock(self):
        def filed(*later):
            row=sub(); recent=row['filings']['recent']
            for form in later:
                for key,value in (('form',form),('fileNumber','001-35752'),('filingDate','2026-12-14'),
                                  ('accessionNumber','0001354457-26-001193'),('primaryDocument','xslF25X02/primary_doc.xml')):
                    recent[key]=[value,*recent[key]]
            return eq.periodic(row,CIK,'ARCC','NASDAQ','bdc',TODAY)
        self.assertEqual(filed('25-NSE')['accession'],ACC) # WhiteHorse: 7.875% Notes due 2028
        self.assertIsNone(filed('N-54C'))
        self.assertIsNone(filed('15-12B'))

    def test_unreadable_renewal_cannot_block_the_queue_every_night(self):
        proven={'security':[ARCC,'NASDAQ','bdc'],'checked':'2026-12-01','proof':PROOF}
        tried={**proven,'attempted':'2026-12-30'}
        fund=('Testing Income Fund - Closed End Fund','NASDAQ','bdc')
        rank=lambda s,sec,row: eq.queue_rank(s,sec,row,TODAY)
        self.assertLess(rank('ARCC',(ARCC,'NASDAQ','bdc'),proven),rank('NEW',fund,{}))
        self.assertGreater(rank('ARCC',(ARCC,'NASDAQ','bdc'),tried),rank('NEW',fund,{}))
        self.assertLess(rank('GLAD',('Gladstone Capital Corporation - Closed End Fund','NASDAQ','bdc'),{}),rank('AAA',fund,{}))

    def test_503_screener_cannot_add_uncertified_short_names(self):
        cached={'US':{'fetchedAt':TODAY,'source':'nasdaqtrader','items':{'ONE':{'name':'One','exchange':'NASDAQ'},
                                                                      'TWO':{'name':'Two','exchange':'NYSE'}}}}
        screen={s:{'name':s+' Common Stock'} for s in ('ONE','TWO','OXLC','VRNS')}
        with patch.dict(build.MIN_LIST,US=2), patch.dict(build.MIN_US_PARTS,NASDAQ=1,OTHER=1):
            got, typ,_ = build.load_us_list(lambda url:(None,'503'),lambda url:screen,cached,TODAY,lambda msg:None,[])
            self.assertEqual(set(got),{'ONE','TWO'})
            self.assertEqual(typ,'nasdaq screener')
            empty,_,_=build.load_us_list(lambda url:(None,'503'),lambda url:screen,{},TODAY,lambda msg:None,[])
            self.assertFalse(empty)

    def test_liquid_disappearance_is_observational_only_and_needs_new_trades(self):
        fields=['symbol','asOf','turnover20']
        previous={'markets':{'US':{'scope':'full','asOf':'2026-12-29','rows':[
            ['OUT','2026-12-29',10_000_000],['LOW','2026-12-29',9_999_999],['STAY','2026-12-29',12_000_000]]}}}
        watch=eq.watch_candidates(previous,fields,{'STAY':{}},TODAY)
        self.assertEqual(watch,{'OUT':'2026-12-29'})
        bar={'symbol':'OUT','quoteType':'EQUITY','close':12,'volume':1000,'date':'2026-12-30'}
        self.assertEqual(eq.still_quoted(watch,{'OUT':bar},'2026-12-30'),['OUT'])
        for bad in ({'volume':0},{'symbol':'STAY'},{'quoteType':'ETF'},{'date':'2026-12-29'}):
            self.assertFalse(eq.still_quoted(watch,{'OUT':{**bar,**bad}},'2026-12-30'))
        src=next(s for s in SOURCES if s.id=='universe-us')
        doc={'markets':{'US':{'asOf':'2026-12-30','counts':{'stale':0,'missing':0},'quotedRosterExits':['OUT']}},'generatedAt':'2026-12-31T09:45:00Z'}
        result=evaluate(src,doc,datetime(2026,12,31,10,tzinfo=timezone.utc))
        self.assertIn('OUT',result['reason'])
        del doc['markets']['US']['quotedRosterExits']
        self.assertEqual(result['status'],evaluate(src,doc,datetime(2026,12,31,10,tzinfo=timezone.utc))['status'])

    def test_returned_issuer_enters_existing_archive_recheck_and_diagnostic_quotes_never_do(self):
        with TemporaryDirectory() as tmp:
            args = build.parse_args(["--cache-dir", tmp+"/cache", "--report-dir", tmp+"/report",
                                     "--archive-dir", tmp+"/archive", "--markets", "US"])
            now = datetime(2026, 12, 31, 23, tzinfo=timezone.utc)
            job = build.Run(args, now=now, log=lambda *_: None)
            nasdaq, other = listed_symbols()
            job.listing["US"] = directory.parse_us_listed(nasdaq, other, today=TODAY, proved_classes={
                "ARCC": {"exchange":"NASDAQ","name":ARCC,"title":COMMON}})
            job.roster_watch = {"NOTIN":"2026-12-29"}
            job.yahoo_ready = True
            def quote(names, label):
                self.assertEqual(set(names), {"ARCC","NOTIN"})
                return {sym: {"symbol":sym,"date":TODAY,"close":11,"volume":10,"quoteType":"EQUITY"} for sym in names}
            with patch.object(job,"quote_bars",side_effect=quote):
                job.load_quote_snapshots()
            self.assertEqual(job.quoted_roster_exits, ["NOTIN"])
            self.assertEqual(set(job.snapshots["US"]["bars"]), {"ARCC"})
            self.assertEqual(set(job.quote_extra), {"ARCC"})
            job.stale_us = {"ARCC":"2026-11-20"}
            self.assertEqual(job.plan(), [("ARCC","full","adjusted")])
            self.assertFalse(list(Path(tmp, "archive").glob("**/*.csv")))

    def test_only_complete_primary_directory_may_replace_checks_in_shared_lane(self):
        nasdaq,other=listed_symbols()
        with TemporaryDirectory() as tmp:
            path=Path(tmp,"issued.json")
            path.write_text('{"version":1,"classes":{}}')
            def deny(*_):
                self.fail("no SEC call for truncated, old, or missing directories")
            self.assertFalse(collector.refresh(path,TODAY,lambda _:nasdaq,deny))
            self.assertEqual(path.read_text(),'{"version":1,"classes":{}}')
            # Follow an ordinary completed SEC verification through the saved
            # private receipt into the read-only universe consumer.
            nas = nasdaq.replace(FOOT, "PAD|Ordinary Common Stock|Q|N|N|100|N|N\n"*1001+FOOT)
            oth = other.replace(FOOT, "PAD|Ordinary Common Stock|N|PAD|N|100|N|PAD\n"*1001+FOOT)
            fetch = lambda name: nas if name.startswith("nasdaq") else oth  # noqa: E731
            def get(url,*_):
                if url == eq.MAPPING:
                    return json.dumps({"fields":["cik","ticker","exchange"],"data":[[1287750,"ARCC","Nasdaq"]]}).encode()
                if "submissions" in url:
                    return json.dumps(sub()).encode()
                return cover("10-Q",("ARCC",COMMON,"NASDAQ")).encode()
            self.assertTrue(collector.refresh(path,TODAY,fetch,get))
            self.assertFalse(collector.refresh(path,TODAY,fetch,deny))
            with patch.object(eq,"CACHE",str(path)):
                self.assertIn("ARCC",build.Run.load_us_classes(type("Job", (), {"today":TODAY})(),
                    directory.listed_class_candidates(nas,oth,TODAY)))
            # Test the actual machine-readable exchange for OXSQ: D is still
            # listed. Roster membership alone never certifies a price or a bar.
            for status,want in (("D",True),("E",True),("H",False)):
                raw=nasdaq.replace("|Q|N|N|100",f"|Q|N|{status}|100")
                self.assertEqual("ARCC" in directory.listed_class_candidates(raw,other,TODAY),want)

    def test_read_only_audit_covers_every_archived_symbol(self):
        nasdaq,other=listed_symbols()
        with TemporaryDirectory() as tmp:
            p=Path(tmp); (p/'manifest.json').write_text(json.dumps({'markets':{'us':{'symbols':['ARCC','OLD','OXLC','BIPC','VRNS','ITUB']}}}))
            doc={'markets':{'US':{'scope':'full','rows':[['OLD']]}},'fields':['symbol']}
            rows=audit.classify(p,doc,nasdaq,other,TODAY)
            self.assertEqual({r[0] for r in rows},{'ARCC','OXLC','BIPC','VRNS','ITUB'})
            self.assertEqual({r[1] for r in rows if r[0] in ('BIPC','VRNS')},{'not-in-current-directory'})
            self.assertEqual({r[1] for r in rows if r[0] in ('ARCC','OXLC')},{'needs-SEC-bdc'})
