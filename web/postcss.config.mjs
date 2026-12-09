// Tailwind CSS runs as a PostCSS plugin: it reads the class names used in our files and
// writes only the CSS they need (decision 0019).
const config = {
  plugins: { "@tailwindcss/postcss": {} },
};

export default config;
