/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#09090B',
        velvet: '#111114',
        graphite: '#18181D',
        champagne: {
          DEFAULT: '#F5C478',
          hover: '#EAB35C',
          deep: '#C98A32',
        },
        alabaster: '#FAFAFA',
        ash: '#A1A1AA',
      },
      fontFamily: {
        display: ['"Instrument Serif"', 'Georgia', 'serif'],
        sans: ['"Plus Jakarta Sans"', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
    },
  },
  plugins: [],
};
