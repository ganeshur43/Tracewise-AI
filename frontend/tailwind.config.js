export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: { base: '#0B1020', surface: '#111827', primary: '#6D8EFF', healthy: '#34D399', warning: '#FBBF24', critical: '#FB7185' },
      borderRadius: { card: '12px', control: '8px' },
      fontFamily: { sans: ['Inter', 'system-ui', 'sans-serif'], mono: ['JetBrains Mono', 'ui-monospace', 'monospace'] }
    }
  },
  plugins: []
}
