/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,jsx,ts,tsx}", "./public/index.html"],
  theme: {
    extend: {
      colors: {
        bg: {
          900: "#0b1020",
          800: "#0f1630",
          700: "#141f3f"
        }
      }
    }
  },
  plugins: []
};
