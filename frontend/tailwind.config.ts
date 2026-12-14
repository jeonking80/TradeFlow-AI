import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        maritime: {
          950: "#090f1d",
          900: "#0f172a",
          800: "#1e293b",
          700: "#334155",
          600: "#0369a1",
          500: "#0284c7",
        },
      },
    },
  },
  plugins: [],
};

export default config;
