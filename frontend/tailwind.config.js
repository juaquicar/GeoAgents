import typography from '@tailwindcss/typography';

export default {
  content: ['./index.html', './src/**/*.js'],
  theme: {
    extend: {
      typography: { invert: { css: { '--tw-prose-body': '#cbd5e1' } } },
    },
  },
  plugins: [typography],
};
