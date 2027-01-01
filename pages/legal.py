"""Apex legal pages."""

from dash import dcc, html

from components.i18n import t


IMPRESSUM_DE = """
**Angaben gemäß Paragraph 5 DDG (Digitale-Dienste-Gesetz)**

**Fundation GmbH**  
Hibbelenstr. 10  
51107 Köln  
Deutschland

Geschäftsführer: Cosmin Novac  
E-Mail: info@fundation.one  
Internet: https://www.fundation.one

**Apex Portfolio**  
Website: https://apexportfolio.de/

**Steuerliche Angaben**  
Zuständiges Finanzamt: Finanzamt Köln-Ost  
Umsatzsteuer-Identifikationsnummer: DE360847938

Die Europäische Kommission stellt eine Plattform zur außergerichtlichen Online-Streitbeilegung bereit: https://ec.europa.eu/consumers/odr/  
Wir sind weder verpflichtet noch bereit, an einem Streitbeilegungsverfahren vor einer Verbraucherschlichtungsstelle teilzunehmen.

---

**Verantwortlich für den Inhalt nach Paragraph 18 Abs. 2 MStV (Medienstaatsvertrag)**

Fundation GmbH  
Hibbelenstr. 10  
51107 Köln  
Deutschland

---

**Haftung für Inhalte**

Die Inhalte dieser Seiten wurden mit größter Sorgfalt erstellt. Für die Richtigkeit, Vollständigkeit und Aktualität der Inhalte können wir jedoch keine Gewähr übernehmen. Apex stellt Informationen, Analysen und Simulationen bereit, ersetzt aber keine Finanz-, Anlage-, Steuer- oder Rechtsberatung.

Als Diensteanbieter sind wir nach den allgemeinen Gesetzen für eigene Inhalte auf diesen Seiten verantwortlich. Wir sind jedoch nicht verpflichtet, übermittelte oder gespeicherte fremde Informationen zu überwachen oder nach Umständen zu forschen, die auf eine rechtswidrige Tätigkeit hinweisen. Bei Bekanntwerden entsprechender Rechtsverletzungen werden wir diese Inhalte umgehend entfernen.

**Haftung für Links**

Unser Angebot kann Links zu externen Webseiten Dritter enthalten. Auf deren Inhalte haben wir keinen Einfluss. Für die Inhalte der verlinkten Seiten ist stets der jeweilige Anbieter oder Betreiber verantwortlich.

**Urheberrecht**

Die durch die Seitenbetreiber erstellten Inhalte und Werke auf diesen Seiten unterliegen dem deutschen Urheberrecht. Eine Vervielfältigung, Bearbeitung, Verbreitung oder sonstige Verwertung außerhalb der Grenzen des Urheberrechts bedarf der schriftlichen Zustimmung des jeweiligen Autors bzw. Erstellers.
"""


IMPRESSUM_EN = """
**Legal Notice according to Paragraph 5 DDG (German Digital Services Act)**

**Fundation GmbH**  
Hibbelenstr. 10  
51107 Cologne  
Germany

Managing Director: Cosmin Novac  
Email: info@fundation.one  
Web: www.fundation.one

**Apex Portfolio**  
Website: https://apexportfolio.de/

**Tax information**  
Competent tax office: Finanzamt Koeln-Ost  
VAT ID: DE360847938

The European Commission provides a platform for online dispute resolution: https://ec.europa.eu/consumers/odr/  
We are neither obliged nor willing to participate in dispute resolution proceedings before a consumer arbitration board.

---

**Responsible for content according to Paragraph 18 (2) MStV (German Interstate Media Treaty)**

Fundation GmbH  
Hibbelenstr. 10  
51107 Cologne  
Germany

---

**Liability for content**

The contents of these pages were created with great care. However, we cannot guarantee their accuracy, completeness, or timeliness. Apex provides information, analytics, and simulations, but does not replace financial, investment, tax, or legal advice.

As a service provider, we are responsible for our own content on these pages under general law. We are not obliged to monitor transmitted or stored third-party information or to investigate circumstances indicating illegal activity. If we become aware of legal violations, we will remove the relevant content promptly.

**Liability for links**

Our offer may contain links to external third-party websites. We have no influence over their content. The respective provider or operator is responsible for the linked pages.

**Copyright**

The content and works created by the site operators are subject to German copyright law. Reproduction, editing, distribution, or any other use outside the limits of copyright law requires written consent from the respective author or creator.
"""


PRIVACY_DE = """
## Datenschutzerklärung

**Stand:** 1. Januar 2027

Diese Datenschutzerklärung erklärt, welche personenbezogenen Daten wir bei der Nutzung von Apex Portfolio ("Apex") verarbeiten, zu welchen Zwecken dies geschieht und welche externen Dienste dabei eingesetzt werden. Wir legen offen, welche Cloud-Dienste beteiligt sind, damit Sie eine informierte Entscheidung treffen können.

## Verantwortlicher

Fundation GmbH  
Hibbelenstr. 10  
51107 Köln  
Deutschland

Vertretungsberechtigt: Cosmin Novac  
E-Mail: info@fundation.one  
Impressum: https://apexportfolio.de/impressum

## Grundsatz: ausschließlich lokale Speicherung

Apex ist so gestaltet, dass Ihre Portfolio- und Zugangsdaten **ausschließlich in Ihrem Browser** verbleiben. Eine Anmeldung ist nicht erforderlich, und es findet **keine** Speicherung dieser Daten in einem Cloud-Speicher statt.

- Ihre synchronisierten Portfolio-Daten und Ihre verschlüsselten Trade-Republic-Zugangsdaten werden ausschließlich lokal in Ihrem Browser (verschlüsseltes localStorage) gespeichert.
- Es erfolgt keine geräteübergreifende Speicherung; löschen Sie Ihren Browser-Speicher, sind diese Daten entfernt.

Eine Synchronisierung läuft auf unserem Server, weil die Verbindung zu Trade Republic nicht aus Ihrem Browser heraus aufgebaut werden kann. Währenddessen hält der Server die Sitzungsdaten und die abgerufenen Daten im Arbeitsspeicher, und er behält danach eine Arbeitskopie im Arbeitsspeicher, damit die aufgerufenen Seiten dargestellt werden können, ohne Ihr Portfolio hin- und herzusenden. Nichts davon wird auf die Festplatte des Servers geschrieben, und alles ist nach einem Neustart des Prozesses verschwunden. Die Sitzungs-Cookies liegen nur für die Dauer einer Synchronisierung im Arbeitsspeicher-Verzeichnis und werden danach entfernt; die dauerhafte Kopie liegt verschlüsselt in Ihrem Browser und wird zu Beginn der nächsten Synchronisierung an den Server zurückgegeben. Dauerhaft festgehalten wird auf dem Server nur, wie weit eine Synchronisierung gekommen ist, wann sie begann und ob sie erfolgreich war: weder Wertpapiere noch Stückzahlen oder Beträge kommen darin vor, und dasselbe gilt für unsere Server-Logs (siehe "Hosting und Server-Logs" sowie "Trade-Republic-Synchronisierung").

## Welche Daten wir verarbeiten

Je nach Nutzung von Apex können insbesondere folgende Daten verarbeitet werden:

- technische Zugriffsdaten wie IP-Adresse, Zeitpunkt des Abrufs, Browser, Betriebssystem und angefragte URL,
- Portfolio-, Positions-, Cash- und Transaktionsdaten, wenn Sie eine Trade-Republic-Synchronisierung starten,
- lokal eingegebene Analyse-, Backtesting- und Simulationsparameter,
- Kommunikationsdaten, wenn Sie uns kontaktieren.

## Zwecke und Rechtsgrundlagen

Wir verarbeiten Daten, um Apex bereitzustellen, Portfolio-Synchronisierung und Analysen auszuführen, die Sicherheit der Anwendung zu gewährleisten und Anfragen zu beantworten.

Rechtsgrundlagen sind insbesondere Vertragserfüllung und vorvertragliche Maßnahmen nach Art. 6 Abs. 1 lit. b DSGVO, berechtigte Interessen nach Art. 6 Abs. 1 lit. f DSGVO sowie, soweit erforderlich, Ihre Einwilligung nach Art. 6 Abs. 1 lit. a DSGVO (z. B. bei Nutzung optionaler KI-Funktionen).

## Eingesetzte Dienste und Cloud-Anbieter

Zur Bereitstellung von Apex setzen wir die folgenden externen Dienste ein. Wir bemühen uns um vollständige Transparenz; dies sind alle Dienste, an die im Rahmen der Nutzung Daten übermittelt werden können:

- **Microsoft Azure (Hosting)**: Microsoft Ireland Operations Limited / Microsoft Corporation. Betrieb der Server- und Anwendungsinfrastruktur (App Service). Verarbeitet technische Zugriffs- und Server-Logdaten. Es werden **keine** Portfolio- oder Zugangsdaten in einem Cloud-Speicher abgelegt.
- **OpenAI (optionale KI-Funktionen)**: OpenAI, L.L.C., USA (bzw. OpenAI Ireland Ltd.). Verarbeitung Ihrer Eingaben **nur**, wenn Sie KI-Funktionen nutzen und einen OpenAI API-Key hinterlegen.
- **Yahoo Finance / yfinance (Marktdaten)**: Yahoo. Abruf von Benchmark-, Kurs- und Vergleichsdaten. Dabei können technische Anfragen an diesen Anbieter entstehen.
- **Google Fonts (Schriftarten)**: Google Ireland Limited. Zur einheitlichen Darstellung wird die Schriftart "Inter" von Google-Servern (fonts.googleapis.com, fonts.gstatic.com) geladen; dabei wird Ihre IP-Adresse an Google übermittelt.
- **Content-Delivery-Networks (z. B. jsDelivr)**: zum Ausliefern von Stylesheets, Icons und Skripten. Dabei kann Ihre IP-Adresse an den jeweiligen CDN-Anbieter übermittelt werden.
- **Trade Republic**: Trade Republic Bank GmbH. Datenabruf ausschließlich auf Ihre Veranlassung (siehe unten). Apex ist kein Angebot von Trade Republic und steht nicht mit Trade Republic in Verbindung.

## Hosting und Server-Logs

Apex wird über Microsoft Azure bereitgestellt. Zur Bereitstellung der Website können technische Zugriffsdaten (z. B. IP-Adresse, Zeitpunkt, angefragte URL) in Server-Logs verarbeitet werden. Diese Verarbeitung dient dem sicheren und stabilen Betrieb (Art. 6 Abs. 1 lit. f DSGVO).

## Besuchszählung

Wir zählen, wie viele Personen Apex pro Tag nutzen, welche Seiten sie öffnen, ob sie dort etwas bedienen und ob sie ihr Portfolio mit Trade Republic synchronisieren. Dafür setzen wir keine Cookies, speichern nichts in Ihrem Browser und geben keine Daten an Dritte weiter. Unser Server bildet aus Ihrer IP-Adresse, Ihrer Browserkennung und einem täglich neuen Zufallswert eine Prüfsumme, damit Sie pro Tag nur einmal gezählt werden. Ihre IP-Adresse speichern wir dabei nicht. Nach Ablauf des Tages werden Prüfsummen und Zufallswert mit dem nächsten gezählten Besuch gelöscht, und es bleiben nur Tagessummen ohne Personenbezug. Rechtsgrundlage ist unser berechtigtes Interesse an der Verbesserung von Apex (Art. 6 Abs. 1 lit. f DSGVO).

## Trade-Republic-Synchronisierung

Wenn Sie die Trade-Republic-Synchronisierung aktivieren, verwendet Apex die von Ihnen eingegebenen Zugangsdaten bzw. eine bestehende Sitzung, um Portfolio-, Positions-, Cash-, Transaktions- und Preisdaten abzurufen und in Apex auszuwerten. Diese Synchronisierung erfolgt nur, wenn Sie sie auslösen oder eine gespeicherte Sitzung zur erneuten Verbindung nutzen.

Während einer aktiven Synchronisierung verarbeitet unser Server vorübergehend die für die Verbindung erforderlichen Sitzungscookies und die abgerufenen Daten, um die Synchronisierung durchzuführen. Diese serverseitige Verarbeitung ist technisch erforderlich und transient. Eine dauerhafte Speicherung Ihrer Portfolio- und Zugangsdaten erfolgt ausschließlich lokal in Ihrem Browser; es findet keine Ablage in einem Cloud-Speicher statt.

## Externe Marktdaten

Apex kann externe Marktdatenquellen wie Yahoo Finance bzw. yfinance nutzen, um Benchmarks, Kursdaten oder Vergleichsdaten abzurufen. Dabei können technische Anfragen an diese Anbieter entstehen.

## Optionale KI-Funktionen

Wenn Sie KI-Funktionen nutzen und einen OpenAI API-Key hinterlegen, können Ihre Eingaben zur Verarbeitung an OpenAI übermittelt werden. Dies geschieht nur für die jeweils genutzte KI-Funktion und auf Grundlage Ihrer Einwilligung.

## Cookies und lokale Speicherung

Apex nutzt Browser-Speicher (localStorage/sessionStorage) und vergleichbare Technologien, soweit sie für Spracheinstellungen, Theme, Sitzungen und App-Funktionalität erforderlich sind. Der Browser-Speicher dient als alleiniger Speicherort für Ihre synchronisierten Portfolio- und Zugangsdaten.

## Datenübermittlung in Drittländer

Einige der eingesetzten Dienste (insbesondere OpenAI sowie ggf. Google) können Daten in den USA verarbeiten. Soweit ein Transfer in ein Drittland erfolgt, stützen wir diesen auf geeignete Garantien, insbesondere das EU-US Data Privacy Framework und/oder die Standardvertragsklauseln der EU-Kommission gemäß Art. 46 DSGVO.

## Speicherdauer

Wir speichern personenbezogene Daten nur so lange, wie dies für die jeweiligen Zwecke erforderlich ist oder gesetzliche Aufbewahrungspflichten bestehen. Lokal in Ihrem Browser gespeicherte Portfolio- und Zugangsdaten können Sie jederzeit selbst löschen, indem Sie den Browser-Speicher leeren.

## Ihre Rechte

Sie haben nach der DSGVO insbesondere das Recht auf Auskunft, Berichtigung, Löschung, Einschränkung der Verarbeitung, Datenübertragbarkeit sowie Widerspruch gegen bestimmte Verarbeitungen. Soweit eine Verarbeitung auf Einwilligung beruht, können Sie diese jederzeit mit Wirkung für die Zukunft widerrufen.

Sie haben zudem das Recht, sich bei einer Datenschutzaufsichtsbehörde zu beschweren.

## Kontakt

Bei Fragen zum Datenschutz erreichen Sie uns unter: info@fundation.one
"""


PRIVACY_EN = """
## Privacy Policy

**Last updated:** 1 January 2027

This Privacy Policy explains which personal data we process when you use Apex Portfolio ("Apex"), for which purposes, and which external services are involved. We disclose every cloud service involved so you can make an informed decision.

## Controller

Fundation GmbH  
Hibbelenstr. 10  
51107 Cologne  
Germany

Represented by: Cosmin Novac  
Email: info@fundation.one  
Legal notice: https://apexportfolio.de/impressum

## Principle: local storage only

Apex is designed so that your portfolio and credential data stays **only in your browser**. No sign-in is required, and this data is **never** stored in any cloud storage.

- Your synced portfolio data and your encrypted Trade Republic credentials are stored solely in your browser (encrypted localStorage).
- There is no cross-device storage; clearing your browser storage removes this data.

Regardless of this, personal data is processed transiently on our servers where technically required to operate the application (see "Hosting and server logs" and "Trade Republic sync").

## Data we process

Depending on how you use Apex, we may process:

- technical access data such as IP address, request time, browser, operating system, and requested URL,
- portfolio, position, cash, and transaction data if you start a Trade Republic sync,
- analysis, backtesting, and simulation parameters entered in the app,
- communication data if you contact us.

## Purposes and legal bases

We process data to provide Apex, perform portfolio sync and analysis, secure the application, and respond to requests.

The legal bases include performance of a contract or pre-contractual measures under Art. 6(1)(b) GDPR, legitimate interests under Art. 6(1)(f) GDPR, and, where required, your consent under Art. 6(1)(a) GDPR (e.g. for optional AI features).

## Services and cloud providers we use

To provide Apex, we use the following external services. In the interest of full transparency, these are all services to which data may be transmitted when you use Apex:

- **Microsoft Azure (hosting)**: Microsoft Ireland Operations Limited / Microsoft Corporation. Operates the server and application infrastructure (App Service). Processes technical access and server log data. **No** portfolio or credential data is placed in any cloud storage.
- **OpenAI (optional AI features)**: OpenAI, L.L.C., USA (or OpenAI Ireland Ltd.). Processes your inputs **only** if you use AI features and provide an OpenAI API key.
- **Yahoo Finance / yfinance (market data)**: Yahoo. Retrieval of benchmark, price, and comparison data. Technical requests may be sent to this provider.
- **Google Fonts (web fonts)**: Google Ireland Limited. The "Inter" font is loaded from Google servers (fonts.googleapis.com, fonts.gstatic.com) for consistent rendering; your IP address is transmitted to Google in the process.
- **Content delivery networks (e.g. jsDelivr)**: to serve stylesheets, icons, and scripts. Your IP address may be transmitted to the respective CDN provider.
- **Trade Republic**: Trade Republic Bank GmbH. Data is retrieved only on your initiative (see below). Apex is not provided by, affiliated with, or endorsed by Trade Republic.

## Hosting and server logs

Apex is provided via Microsoft Azure. Technical access data (e.g. IP address, time, requested URL) may be processed in server logs to provide the website. This serves secure and stable operation (Art. 6(1)(f) GDPR).

## Visit counting

We count how many people use Apex per day, which pages they open, whether they operate something there and whether they sync their portfolio with Trade Republic. We set no cookies for this, store nothing in your browser and pass no data to third parties. Our server computes a checksum from your IP address, your browser identification and a random value that is new every day, so that you are counted only once per day. We do not store your IP address for this. After the day has ended, the checksums and the random value are deleted with the next counted visit, and only daily totals without any personal reference remain. The legal basis is our legitimate interest in improving Apex (Art. 6(1)(f) GDPR).

## Trade Republic sync

If you activate Trade Republic sync, Apex uses the credentials you enter or an existing session to retrieve and evaluate portfolio, position, cash, transaction, and price data. Sync only happens when you trigger it or when a saved session is used to reconnect.

A sync runs on our server, because the connection to Trade Republic cannot be made from your browser. While it runs, the server holds the session cookies and the retrieved data in memory, and it keeps a working copy in memory afterwards so the pages you open can be rendered without sending your portfolio back and forth. None of it is written to the server's disk, and all of it is gone when the process restarts. The session cookies are kept on RAM-backed storage only for the length of a sync and removed afterwards; the lasting copy is held in your browser, encrypted, and sent back to the server at the start of the next sync. What the server does write down is limited to how far a sync has got, when it started and whether it succeeded: no instrument, quantity or amount appears in it, and the same is true of our server logs. Your portfolio and credential data is stored durably only in your browser; it is never placed in any cloud storage.

## External market data

Apex may use external market data sources such as Yahoo Finance or yfinance to retrieve benchmark, price, or comparison data. Technical requests may be sent to these providers for that purpose.

## Optional AI features

If you use AI features and provide an OpenAI API key, your inputs may be sent to OpenAI for processing. This only happens for the AI feature you use and on the basis of your consent.

## Cookies and local storage

Apex uses browser storage (localStorage/sessionStorage) and similar technologies where required for language settings, theme, sessions, and app functionality. Browser storage is the sole storage location for your synced portfolio and credential data.

## International data transfers

Some of the services we use (in particular OpenAI, and possibly Google) may process data in the USA. Where a transfer to a third country takes place, we base it on appropriate safeguards, in particular the EU-US Data Privacy Framework and/or the EU Commission's Standard Contractual Clauses under Art. 46 GDPR.

## Retention

We store personal data only as long as required for the relevant purposes or by legal retention obligations. You can delete portfolio and credential data stored locally in your browser at any time by clearing your browser storage.

## Your rights

Under the GDPR, you have rights of access, rectification, deletion, restriction of processing, data portability, and objection to certain processing. Where processing is based on consent, you may withdraw that consent at any time with effect for the future.

You also have the right to lodge a complaint with a data protection supervisory authority.

## Contact

For privacy questions, contact us at: info@fundation.one
"""


def layout(kind: str, lang: str = "en"):
    is_privacy = kind == "privacy"
    title = t("legal.privacy_title" if is_privacy else "legal.impressum", lang)
    text = (PRIVACY_DE if lang == "de" else PRIVACY_EN) if is_privacy else (IMPRESSUM_DE if lang == "de" else IMPRESSUM_EN)
    return html.Div([
        dcc.Link(t("legal.back", lang), href="/", className="legal-back-link"),
        html.H1(title, className="legal-title"),
        # The text itself exists in German and English only.
        html.P(t("legal.english_only", lang), className="text-muted") if lang not in ("de", "en") else None,
        dcc.Markdown(text, className="legal-text"),
    ], className="legal-page")
