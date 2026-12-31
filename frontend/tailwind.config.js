/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./features/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        wa: {
          bg: "#efeae2",
          panel: "#f0f2f5",
          header: "#075e54",
          teal: "#00a884",
          bubbleUser: "#d9fdd3",
          bubbleBot: "#ffffff",
        },
      },
    },
  },
  plugins: [],
};
