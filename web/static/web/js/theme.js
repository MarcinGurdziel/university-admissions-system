let savingTheme = false;

document.addEventListener('submit', async (event) => {
  const form = event.target;
  const requestedTheme = event.submitter?.value;
  if (!form.matches('[data-theme-form]') || !['light', 'dark'].includes(requestedTheme)) return;
  event.preventDefault();
  if (savingTheme || document.documentElement.dataset.theme === requestedTheme) return;

  const error = form.querySelector('.theme-error');
  const data = new FormData(form);
  data.set('theme', requestedTheme);
  error.hidden = true;
  savingTheme = true;
  form.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(form.action, {
      method: 'POST',
      headers: { Accept: 'application/json' },
      body: data,
    });
    if (!response.ok) throw new Error();
    const { theme } = await response.json();
    if (theme !== requestedTheme) throw new Error();

    document.documentElement.dataset.theme = theme;
    document.querySelectorAll('[data-theme-form] button').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.value === theme));
    });
    document.querySelectorAll('[data-theme-form] .theme-error').forEach((element) => { element.hidden = true; });
  } catch {
    error.textContent = 'Nie udało się zapisać motywu. Spróbuj ponownie.';
    error.hidden = false;
  } finally {
    form.removeAttribute('aria-busy');
    savingTheme = false;
  }
});
