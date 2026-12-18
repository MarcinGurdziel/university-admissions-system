# Architektura systemu

Aktualny opis decyzji architektonicznych oraz ewolucji systemu (od monolitu modułowego v1.0 do architektury 4 mikroserwisów z Apache Kafka v2.0):

- [DECYZJE-ARCHITEKTURY.md](DECYZJE-ARCHITEKTURY.md) — rejestr decyzji `ADR-01..ADR-07`, porównanie wariantów, TCO i ryzyka ilościowe;
- [ARCHITEKTURA-MIKROSERWISY.md](ARCHITEKTURA-MIKROSERWISY.md) — dekompozycja monolitu (*Strangler Fig*, *Database per Service*), 4 wdrożone mikroserwisy + 8 usług docelowych całej uczelni, Apache Kafka KRaft oraz konteneryzacja dedykowana per klient;
- [CYKL-ZYCIA-I-TESTOWANIE.md](CYKL-ZYCIA-I-TESTOWANIE.md) — 6 etapów SDLC, strategia testowania, dowody wpływu testów na poprawki kodu oraz potok CI/CD GitHub Actions;
- [KONTEKST-BIZNESOWY-I-RYZYKA.md](KONTEKST-BIZNESOWY-I-RYZYKA.md) — wartość biznesowa, mapa interesariuszy, perspektywy rozwoju oraz analiza ryzyk i ograniczeń.

Modele i uzasadnienia wyraźnie odróżniają wdrożone komponenty od usług projektowanych dla całej uczelni.
