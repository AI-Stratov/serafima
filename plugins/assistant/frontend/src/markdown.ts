import createDOMPurify, {type DOMPurify} from 'dompurify';
import {Marked} from 'marked';

const parser = new Marked({
  async: false,
  gfm: true,
  renderer: {
    html: () => '',
    image: () => '',
    link({tokens, href}) {
      const label = this.parser.parseInline(tokens);
      const url = allowedUrl(href);
      if (url === null) return label;
      const escaped = document.createElement('span');
      escaped.textContent = url;
      return label === escaped.innerHTML ? label : `${label} (${escaped.innerHTML})`;
    },
  },
});

let purifier: DOMPurify | null = null;

function allowedUrl(value: string): string | null {
  try {
    const url = new URL(value);
    return (url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export function renderReply(text: string): string {
  if (purifier === null) {
    purifier = createDOMPurify(window);
  }
  return purifier.sanitize(parser.parse(text, {async: false}), {
    ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'del', 'ul', 'ol', 'li', 'blockquote', 'pre', 'code', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'table', 'thead', 'tbody', 'tr', 'th', 'td'],
    ALLOWED_ATTR: ['start'],
    ALLOWED_NAMESPACES: ['http://www.w3.org/1999/xhtml'],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
    RETURN_TRUSTED_TYPE: false,
  });
}
