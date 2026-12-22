// The header mark lives in one file: swap web/logo.svg and the header follows.
const slot = document.getElementById('brand-mark');
if (slot) {
  fetch('./static/logo.svg')
    .then((response) => (response.ok ? response.text() : ''))
    .then((markup) => { if (markup) slot.innerHTML = markup; })
    .catch(() => {});
}
