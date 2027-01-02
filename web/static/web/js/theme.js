/* ==========================================================================
 * Rekrutacja PK — przełączanie motywu kolorystycznego (jasny / ciemny) bez przeładowania
 * Przechwytuje formularze z atrybutem [data-theme-form] (w menu konta i na stronie
 * Bezpieczeństwo), wysyła wybór użytkownika do widoku /wyglad w trybie JSON, a następnie
 * natychmiast aktualizuje wygląd strony oraz stan wszystkich przełączników motywu.
 * ========================================================================== */

// Blokada zapobiegająca nakładaniu się równoległych żądań zapisu motywu przy szybkich kliknięciach
let savingTheme = false;

// Delegowany nasłuch na wysłanie dowolnego formularza zmiany motywu w obrębie strony
document.addEventListener('submit', async (event) => {
  const form = event.target;
  const requestedTheme = event.submitter?.value;
  // Ignorujemy inne formularze oraz nieoczekiwane wartości spoza listy dozwolonych motywów
  if (!form.matches('[data-theme-form]') || !['light', 'dark'].includes(requestedTheme)) return;
  event.preventDefault();
  // Nie wysyłamy żądania, jeśli poprzedni zapis jeszcze trwa albo wybrany motyw jest już aktywny
  if (savingTheme || document.documentElement.dataset.theme === requestedTheme) return;

  const error = form.querySelector('.theme-error');
  const data = new FormData(form);
  data.set('theme', requestedTheme);
  error.hidden = true;
  savingTheme = true;
  // Oznaczamy formularz jako zajęty (CSS zmienia kursor na „progress”, a czytniki ekranu widzą stan pracy)
  form.setAttribute('aria-busy', 'true');
  try {
    // Zapisujemy motyw po stronie serwera (z tokenem CSRF pobranym z formularza)
    const response = await fetch(form.action, {
      method: 'POST',
      headers: { Accept: 'application/json' },
      body: data,
    });
    if (!response.ok) throw new Error();
    const { theme } = await response.json();
    if (theme !== requestedTheme) throw new Error();

    // Nakładamy potwierdzony motyw na cały dokument i synchronizujemy wszystkie przełączniki na stronie
    document.documentElement.dataset.theme = theme;
    document.querySelectorAll('[data-theme-form] button').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.value === theme));
    });
    document.querySelectorAll('[data-theme-form] .theme-error').forEach((element) => { element.hidden = true; });
  } catch {
    // W razie błędu sieci lub odrzucenia po stronie serwera pokazujemy czytelny komunikat przy formularzu
    error.textContent = 'Nie udało się zapisać motywu. Spróbuj ponownie.';
    error.hidden = false;
  } finally {
    // Zawsze zdejmujemy blokadę, aby użytkownik mógł ponowić próbę zmiany motywu
    form.removeAttribute('aria-busy');
    savingTheme = false;
  }
});
