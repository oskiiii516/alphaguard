/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ag: {
          bg: '#0B0F17',
          panel: '#121824',
          elevated: '#182030',
          border: '#232E42',
          text: '#E6EDF7',
          muted: '#8B9BB4',
          up: '#F04438',
          down: '#12B76A',
          warn: '#F79009',
          accent: '#3B82F6',
        },
      },
    },
  },
  plugins: [],
};
