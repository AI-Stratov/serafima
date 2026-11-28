import '../../front/src/ds/index.js';

await Promise.all(['/tokens.css', '/fonts.css'].map(href => new Promise((done, failed) => {
  const link = Object.assign(document.createElement('link'), {rel: 'stylesheet', href});
  link.onload = done;
  link.onerror = failed;
  document.head.appendChild(link);
})));
