# Cigna Claim Checker

Automatizimi AlayaCare kerkon cdo vizite ne Cigna, lexon detajet e claims qe perputhen dhe ruan output-in Claims me 34 kolonat dhe rregullat e Waystar.

## Perdorimi

1. Hap shortcut-in Cigna Claim Checker ne Desktop me double click.
2. Zgjidh Separate automation window dhe Open Browser. Hyr ne Cigna dhe perfundo MFA, pastaj shko te Claims search.
3. Zgjidh raportin AlayaCare .xlsx me Claim #, Client Name, Member Number, Service Date From dhe Service Date To. Fleta e pare mund te jete bosh. Datat e pavlefshme bllokojne importin.
4. Start Automation vazhdon gjithe radhen, me 5 sekonda mes vizitave. Lere dritaren e automatizimit te lire gjate punes.
5. End Automation ndalon pas veprimit aktual. Start vazhdon nga vizita e pare e papermbaruar, edhe pas mbylljes/rinisjes se programit. New run nis nje kontroll te ri te raportit.

Programi zgjedh Name/Cigna patient ID, ploteson emrin dhe Member Number, klikon Search, hap Claim details, zgjedh of Service dhe Custom date range, vendos datat e vizites dhe klikon Apply. Kontrollon te gjitha faqet e rezultateve. Gjendja bosh njihet vetem nga mesazhi i qarte i portalit; gabimet nuk shenohen Not Found.

## Perputhja dhe output-i

Claim # AlayaCare pa prapashtesen e revisionit (p.sh. 74739 nga 74739 - 0) duhet te perputhet me Provider-assigned account number. Perputhen gjithashtu pacienti, Member Number, intervali i sakte i dates dhe shuma Billed kur eshte e pranishme. Internal Control # nuk perdoret si zevendesim i ketij rregulli. Te gjitha claims qe plotesojne kushtet hapen nga linku i tyre ne tab te perkohshem. Detajet verifikohen para eksportit. Disa claims te nje invoice ruhen ne nje rresht me fusha te numeruara dhe te rreshtuara.

Output-i ruhet pas cdo vizite prane input-it ne <input> - Claims Output/<input> - Claims.xlsx. Input-i origjinal nuk ndryshohet. Open Output File dhe Open Output Folder hapin rezultatin. Nese Excel e bllokon skedarin, ruhet versioni Updated.

PaidAmount dhe Paid amount vijne nga Claim amount paid. Adj. dhe Balance jane Billed minus Paid. Amount ruan Billed te input-it. TRN dhe Claim ID / TRN jane numri Cigna. Invoice Date vjen nga Date Received; Finalized Date nga Date Processed; Payment/Check Date nga Payment Issued. Fushat qe mungojne mbeten bosh; zero ruhet si zero. Rejected/Return to provider dhe Suspense ndjekin rregullat e output-it reference. Kontrolli i perfunduar ka AutomationStatus Done, edhe kur statusi eshte Not Found; gabimet teknike kane Retry later dhe LastError.

## Rikthimi dhe diagnostikimi

Rezultati ruhet ne databazen lokale para eksportit Excel. Nese eksporti deshton pas ruajtjes, rinisja rinderton Excel pa kerkuar serish vizitat e perfunduara. Ndryshimi i permbajtjes se input-it identifikohet me hash dhe krijon run tjeter. Input-i dhe rezultatet ne databaze jane te enkriptuara me Windows DPAPI per perdoruesin aktual. Databaza eshte .local/engine/runs.sqlite3.

Gabimet kalimtare riprovohen deri ne 3 here me rilidhje te sesionit. Gabimet e identitetit nuk riprovohen automatikisht. Open Logs hap logjet e ekzekutimit. Logjet ruajne fazen, kohen dhe stack-un teknik pa kopjuar vlerat e pacientit apo call-log-un e papastruar te browser-it; screenshots automatike jane te caktivizuara. Gabimet e nisjes dhe GUI ruhen ne .local/diagnostics/Logs. launch_cigna.py vendos exception hooks dhe pengon dy instanca te programit.

## Kufij aktuale

Kantime dhe Use my open Edge nuk mbeshtesin ende automatizimin. Claims per batch eshte fushe e rezervuar; Start kontrollon gjithe raportin. Login/MFA kerkon perdoruesin. Emrat pa presje ndahen ne fjalen e pare si First name dhe pjesen tjeter si Last name; paneli lejon korrigjimin e fushave te kerkimit per viziten e radhes.

## Verifikimi

Testet lokale: .venv/Scripts/python.exe -m unittest discover -q. Ato perdorin te dhena sintetike. Prova ne portal me 17/11/2026 verifikoi kerkimin me data, hapjen e disa claims per invoice, leximin e detajeve dhe ruajtjen e output-it real. Gjithe raporti prej 235 vizitash nuk eshte pjese e testit lokal.

Projekti perdor vendor/kantime-engine si varesi lokale. Nuk kerkon kodin e projektit tjeter per t'u nisur. Nisja per debugger gjendet ne .vscode/launch.json; shortcut-i dhe Cigna Claim Checker.cmd hapin launch_cigna.py.
