# Cigna Claim Checker

Automatizimi AlayaCare dhe Kantime kerkon cdo vizite ne Cigna, lexon detajet e claims qe perputhen dhe ruan output-in Claims me 34 kolonat dhe rregullat e Waystar.

Mbështeten edhe daljet `.xlsx` të Collection Transformer v4.0.0 për AlayaCare, KanTime (Aging dhe Invoice), HHAeXchange dhe Availity, si dhe skedarët `.csv` me të njëjtat kolona. Programi njeh `ID_for_Portal`, `Insurance Id`, `AltPatientID`, emrat veçmas ose `PatientName`, `Invoice No.`, `InvoiceNumber` dhe intervalin `Statement Period`. Numri i faturës përdoret për përputhjen me llogarinë në Cigna; `Claim Number` i brendshëm nuk e zëvendëson. Përdoren datat reale të shërbimit (`Date of Service`, `VisitDate` ose statement period), jo dritaret ±7 ditë `StartDate/EndDate` të Transformer-it. Identifikuesit ruajnë zerot në fillim. Fletët ndihmëse që fillojnë me `_` anashkalohen; disa fletë të mundshme të dhënash kërkojnë një skedar me vetëm një fletë të dhënash.

Provat me daljet e prodhuara nga Transformer-i origjinal dhe udhëzimet për përsëritjen e tyre janë te [COLLECTION_TRANSFORMER_TEST_REPORT.md](COLLECTION_TRANSFORMER_TEST_REPORT.md). Testet e zakonshme përfshijnë kopje sintetike të nëntë varianteve të gjeneruara, kontrollin e 10,000 rreshtave dhe mbrojtjen nga formula të pallogaritura, datat e gabuara dhe humbja e saktësisë së identifikuesve numerikë në Excel.

Çdo rresht duhet të ketë emër, mbiemër, numër faturë, data reale dhe identifikuesin e pacientit që përdoret në Cigna. KanTime kërkon edhe DOB dhe kolonën e shumës së faturuar. Transformer-i mund të prodhojë skedarë pa demografi ose me `Not Found`; këto duhen plotësuar përpara automatizimit. Një `Client ID` ose `Account Number` i brendshëm nuk përdoret si MBI. File-t burim nuk ndryshohen; output-i ruan formatin ekzistues Claims. Leximi i formatit verifikohet me të dhëna sintetike; kontrolli në portalin real kërkon hyrje në Cigna.

## Instalimi ne nje kompjuter tjeter

Instalo Python 3.11–3.14 dhe Microsoft Edge, pastaj klono kete repo. Nga dosja e projektit, ne PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Hap `Cigna Claim Checker.cmd` me double click. `vendor/kantime-engine` perfshihet ne repo dhe instalohet nga `requirements.txt`. Hyrja ne Cigna/MFA behet ne kompjuterin e perdoruesit. Per testet lokale:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
```

## Perdorimi

1. Hap shortcut-in Cigna Claim Checker ne Desktop me double click.
2. Zgjidh Separate automation window dhe Open Browser. Hyr ne Cigna dhe perfundo MFA, pastaj shko te Claims search.
3. Zgjidh raportin AlayaCare .xlsx ose Kantime .xlsx/.csv. AlayaCare kerkon Claim #, Client Name, Member Number dhe Service Date From/To. Kantime kerkon First Name, Last Name, DOB, Insurance ID/MBI, Invoice No, Statement Period Start/End Date dhe Invoice Amount (ose aliaset CSV). Fleta e pare mund te jete bosh. Datat e pavlefshme bllokojne importin.
4. Pas zgjedhjes se skedarit, GUI shfaq Analyzing Excel. Perpunimi behet vetem Row by row, sipas rendit te Excel-it. Start Automation vazhdon gjithe radhen. Lere dritaren e automatizimit te lire gjate punes.
5. End Automation ndalon pas veprimit aktual. Start vazhdon nga vizita e pare e papermbaruar, edhe pas mbylljes/rinisjes se programit. New run nis nje kontroll te ri te raportit.

Programi zgjedh Name/Cigna patient ID, ploteson emrin dhe Member Number, klikon Search, hap Claim details, zgjedh of Service dhe Custom date range, vendos datat e vizites dhe klikon Apply. Kontrollon te gjitha faqet e rezultateve. Gjendja bosh njihet vetem nga mesazhi i qarte i portalit; gabimet nuk shenohen Not Found.

Row by row kerkon cdo rresht vecmas sipas rendit te input-it, me identitetin dhe datat e sakta te atij rreshti. Nuk ka grupim apo metode By patient. Vlerat e pandryshuara te formularit verifikohen dhe mbahen pa i rishkruar, por Search dhe leximi i rezultateve behen serish per cdo rresht. Claims qe perputhen hapen deri ne 3 tabs njekohesisht; pastaj lexohet dhe mbyllet grupi para hapjes se grupit tjeter. Tabelat lexohen ne bllok dhe faqosja nuk rinis per cdo claim te se njejtes faqe. Remark codes, Payment/Check Number dhe Payment/Check Date lexohen nga claim-i perkates. GUI tregon rreshtin, datat, faqen e rezultateve, claim-in qe lexohet dhe kohen qe ka kaluar. Rezultati ruhet ne databaze dhe Excel pas cdo rreshti. Stop/Start ruan rezultatet dhe rifillon vetem rreshtat e paperfunduar. Preferenca e vjeter By patient migrohet automatikisht ne Row by row.

Per Kantime, programi zgjedh Date of birth/Cigna patient ID dhe perdor vetem DOB dhe MBI nga Insurance ID. Fushat e emrit, kur mbeten te dukshme, pastrohen perpara kerkimit. Emri ne raport shfaqet si reference. Pas kerkimit filtrohen datat e sherbimit dhe kontrollohen te gjitha faqet. Rezultati duhet te perputhet me MBI, DOB, intervalin e sakte DOS, Invoice No te plote dhe Invoice Amount kur eshte e pranishme. Client ID/Patient ID dhe ICN nuk perdoren si MBI. Kalimi perseri tek AlayaCare zgjedh Name/Cigna patient ID, ku DOB nuk perdoret.

Cdo Search, Apply dhe ndryshim faqeje pret pergjigjen e vet te kerkimit Cigna; tabela e vizites se meparshme nuk merret si rezultat i ri. Trafiku i telemetrise nuk bllokon gatishmerine e claims. Kerkesat e deshtuara ose te paperfunduara te te dhenave bllokojne rezultatin; nuk kthehen ne Not Found. Kolonat e ndryshuara, identiteti/datat qe nuk lexohen dhe shumat e pavlefshme raportohen si gabime.

Importi refuzon Claim # bosh, identifikues te pavlefshem, kolona te dyfishuara, vlera Billed te pavlefshme dhe formula kritike pa rezultat te llogaritur. Per formula, hape input-in ne Excel, lejo llogaritjen dhe ruaje para importit. Billed bosh lejohet; zero ruhet si zero.

## Perputhja dhe output-i

Claim # AlayaCare pa prapashtesen e revisionit (p.sh. 74739 nga 74739 - 0) duhet te perputhet me Provider-assigned account number. Perputhen gjithashtu pacienti, Member Number dhe intervali i sakte i dates. Diferenca mes Billed te input-it dhe Cigna nuk e perjashton claim-in AlayaCare: Amount ruan input-in, Billed Amount ruan shumen Cigna dhe diferenca shenohet te Note(s)/ Follow Up. Kantime vazhdon te kerkoje edhe perputhjen e Invoice Amount kur eshte e pranishme. Internal Control # nuk perdoret si zevendesim i ketij rregulli. Te gjitha claims qe plotesojne kushtet hapen nga linku i tyre ne tab te perkohshem, perfshire claims processed dhe denied te te njejtit invoice. Detajet verifikohen para eksportit. Disa claims te nje invoice ruhen ne nje rresht me fusha te numeruara dhe te rreshtuara. Per te rikontrolluar rezultatet Not Found te ruajtura nga rregulli i vjeter, perdor New run.

Output-i ruhet pas cdo vizite prane input-it ne <input> - Claims Output/<input> - Claims.xlsx. Input-i origjinal nuk ndryshohet. Open Output File dhe Open Output Folder hapin rezultatin. Nese Excel e bllokon skedarin, ruhet versioni Updated; nese edhe ai eshte i hapur, provohen Updated 2, Updated 3 e me radhe. Eksportet pasuese riperdorin emrin e pare te shkrueshem. Karakteret e palejuara XML pastrohen nga teksti. Teksti mbi kufirin Excel prej 32,767 karakteresh jep gabim te qarte pa prere detajet dhe pa zevendesuar output-in ekzistues; rezultatet e ruajtura ne databaze mbeten per rikuperim.

PaidAmount dhe Paid amount vijne nga Claim amount paid. Adj. dhe Balance jane Billed minus Paid. Amount ruan Billed te input-it. TRN dhe Claim ID / TRN jane numri Cigna. Invoice Date vjen nga Date Received; Finalized Date nga Date Processed; Payment/Check Date nga Payment Issued. Fushat qe mungojne mbeten bosh; zero ruhet si zero. Rejected/Return to provider dhe Suspense ndjekin rregullat e output-it reference. Kontrolli i perfunduar ka AutomationStatus Done, edhe kur statusi eshte Not Found. Mospërputhjet e identitetit/claim-it, te dhenat qe nuk lexohen dhe timeout-et pas riprovimeve ruhen me AutomationStatus Manual review, LastError dhe MANUAL REVIEW REQUIRED te Note(s)/ Follow Up. Te dhenat e paverifikuara te portalit nuk eksportohen. Procesi vazhdon me rreshtin tjeter; rreshtat Manual review numerohen si te perpunuar dhe nuk perseriten nga Start. Per nje kontroll te ri automatik perdor New run. Login/MFA, lidhja me browser-in dhe gabimet e ruajtjes mbeten arsye per pauze me progres te ruajtur.

Cdo claim i hapur kontrollohet edhe per Explanation of Remark Codes, pavaresisht statusit ose pageses. Te gjitha kodet (p.sh. PGR, MQH, PS1, IL1) dhe shpjegimet e plota ruhen te Denial Reason dhe Current Reason for Non - Payment, sipas rendit ne portal. Teksti informues dhe Remittance Reports nuk perfshihen. Kur procedurat jane ngarkuar dhe shumat jane verifikuar, mungesa e kolones Remark Codes (ose vlerat bosh/--) lejon qe claim-i pa seksion shpjegimesh te vazhdoje pa pritje dhe riprovime. Nje seksion i dukshem por bosh mbetet gabim. Kur ka kode ne procedura, shpjegimet e tyre jane te detyrueshme. Per te rilexuar edhe claims e perfunduara me versionin e vjeter, perdor New run.

Tabelat lexohen ne grup nga DOM-i, duke ruajtur qelizat bosh, identifikuesit si tekst dhe colspan-et. Kjo shmang thirrjet e perseritura ne browser per cdo qelize. GUI shfaq edhe perqindje me nje shifer dhjetore dhe numerimin e vizitave te perfunduara, p.sh. 0.1% (1/1000).

Kur nje vizite ka disa claims qe perputhen, hapen deri ne 3 tabs detajesh para leximit, qe faqet te ngarkohen njekohesisht. Per 4 claims perdoret 3+1; per 7 perdoret 3+3+1. Pas leximit mbyllen tabs e grupit perpara se te hapet grupi tjeter. Cdo claim verifikohet me identitetin e vet dhe rezultatet ruhen ne rendin origjinal. Stop ose gabimet mbyllin tabs e perkohshme; vizita nuk shenohet Done pa u lexuar te gjitha claims e saj. GUI tregon hapjen dhe leximin e secilit claim.

## Rikthimi dhe diagnostikimi

AD (Payment/Check Number) lexon Remittance Tracking Number nga Payment Details. Kur aty ka --, lexon Remittance Reports dhe lidh numrin me Payment Cleared / Payment Date; nuk perdor rendin e rreshtave. AE (Payment/Check Date) ruan Payment Issued, ose Payment Date nga remittance i lidhur kur data e leshimit mungon. Disa pagesa ruhen me numerim te perputhur ne AD/AE. Referencat ruhen si tekst me zerot ne fillim. Kur numri ose data mungon, eshte e palexueshme ose lidhja e remittance eshte e paqarte, automatizimi ruan te dhenat e verifikuara dhe vazhdon me rreshtin tjeter. Note(s)/ Follow Up merr MANUAL REVIEW REQUIRED dhe udhezimin qe punonjesi te kontrolloje Payment Details dhe Remittance Reports ne Cigna. Fushat e paverifikuara lihen bosh; rreshti ruhet si Done qe Start te mos ngece serish aty. Shuma e pageses merret nga Claim amount paid, jo nga depozita totale e remittance.

HTTP 401 trajtohet si sesion i refuzuar nga Cigna: programi provon nje rifreskim te faqes, pastaj kalon ne pauze nese hyrja ende nuk pranohet. Progresi ruhet dhe vizita e papermbaruar nuk shenohet Done ose Not Found. Hyr perseri ne dritaren e automatizimit, perfundo MFA, kthehu te Claims search dhe shtyp Start per te vazhduar; nuk duhet New run.

Rezultati ruhet ne databazen lokale para eksportit Excel. Nese eksporti deshton pas ruajtjes, rinisja rinderton Excel pa kerkuar serish vizitat e perfunduara. Ndryshimi i permbajtjes se input-it identifikohet me hash dhe krijon run tjeter. Input-i dhe rezultatet ne databaze jane te enkriptuara me Windows DPAPI per perdoruesin aktual. Databaza eshte .local/engine/runs.sqlite3.

Revisioni i validimit v2 hap nje run te ri per rezultatet e prodhuara nga revisioni v1, qe kontrollet e shtuara te mos anashkalohen nga progresi i vjeter. Run-et e vjetra ruhen ne databaze. Rihape programin pas perditesimit qe te ngarkohet kodi i ri.

Gabimet kalimtare riprovohen deri ne 3 here me rilidhje te sesionit. Gabimet e identitetit nuk riprovohen automatikisht. Open Logs hap logjet e ekzekutimit. Logjet ruajne fazen, kohen dhe stack-un teknik pa kopjuar vlerat e pacientit apo call-log-un e papastruar te browser-it; screenshots automatike jane te caktivizuara. Gabimet e nisjes dhe GUI ruhen ne .local/diagnostics/Logs. launch_cigna.py vendos exception hooks dhe pengon dy instanca te programit.

## Kufij aktuale

Use my open Edge nuk mbeshtet ende automatizimin. Claims per batch eshte fushe e rezervuar; Start kontrollon gjithe raportin. Login/MFA kerkon perdoruesin. Emrat AlayaCare pa presje ndahen ne fjalen e pare si First name dhe pjesen tjeter si Last name. Paneli i pacientit eshte vetem per shfaqje; korrigjimet behen ne raportin burim dhe pastaj skedari ringarkohet.

### Kantime

`kantime_input.py` importon CSV/XLSX per kerkimin me DOB dhe MBI. Date of Service perdoret si interval nje-ditor; Statement Period Start/End Date si interval. Cdo rresht ruhet vecmas, perfshire pacientet e perseritur. Mungesa e DOB/MBI, datat e pavlefshme, shumat e pavlefshme, header-at e dyfishuar dhe formulat kritike pa rezultat bllokojne importin. Comments dhe Invoice Notes lexohen si fusha te vecanta. Kantime ka variant dhe revision te vecante ne databazen e enkriptuar; perdor te njejten ruajtje pas cdo vizite, rikuperim dhe output si AlayaCare.

Me 23/11/2026 u validua vetem importi i AR-se reale te dhene: 13 rreshta me DOB dhe Insurance ID. Kerkimi DOB/MBI, faqosja, perputhja DOS, eksporti dhe rikuperimi u testuan ne Edge me server lokal dhe te dhena sintetike. Formulari DOB identifikohet nga etiketa Date of birth/DOB dhe bllokon kerkimin nese mungon ose nuk eshte unik. Kjo rrjedhe nuk eshte verifikuar ende ne portalin real Cigna.

## Verifikimi

Testet lokale: .venv/Scripts/python.exe -m unittest discover -q. Me 30/11/2026 kaluan 190 teste te plota dhe 18 prova shtese me 9 variante te gjeneruara nga Collection Transformer origjinal. Perfshihen prova ne Edge headless me server lokal dhe te dhena sintetike. Mbulohen importi, datat/epoch Excel, identifikuesit, shumat, kerkime te vonuara, gabime HTTP, faqosja, detajet, disa claims/pagesa, GUI, nisja dhe dy instanca, anulimi, riprovimi, rikuperimi i databazes, eksporti atomik, Excel i bllokuar dhe 10,000 rreshta input/output. Ky grup nuk lidhet me portalin real. Shih COLLECTION_TRANSFORMER_TEST_REPORT.md per rezultatet dhe komandat e riprodhimit.

Validimi me raport real eshte prove e vecante qe kerkon login/MFA. Shih ALAYACARE_TEST_REPORT.md per gjendjen dhe kufijte e verifikimit te fundit. Artefaktet reale te QA ruhen vetem ne .local/qa dhe nuk ngarkohen ne Git.

Projekti perdor vendor/kantime-engine si varesi lokale. Nuk kerkon kodin e projektit tjeter per t'u nisur. Nisja per debugger gjendet ne .vscode/launch.json; shortcut-i dhe Cigna Claim Checker.cmd hapin launch_cigna.py.
