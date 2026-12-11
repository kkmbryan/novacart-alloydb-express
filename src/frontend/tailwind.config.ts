import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        nova: {
          50: "#e8f4f6",
          100: "#cde6eb",
          200: "#9dced8",
          300: "#6ab3c2",
          400: "#3793a6",
          500: "#17768b",
          600: "#0f5c6e",
          700: "#0d4d5c",
          800: "#0b3f4a",
          900: "#072c34",
          950: "#041c22",
        },
        coral: {
          50: "#fef4ee",
          100: "#fce4d4",
          200: "#f8c6a7",
          300: "#f2a170",
          400: "#e9803f",
          500: "#d96b27",
          600: "#c0581b",
          700: "#9e4416",
          800: "#7f3615",
          900: "#672d14",
        },
        canvas: "#F7FAFB",
        xray: {
          950: "#070d14",
          900: "#0b1520",
          850: "#112030",
          800: "#182b3f",
          700: "#28415a",
        },
      },
      fontFamily: {
        sans: [
          '"Plus Jakarta Sans"',
          "Inter",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          '"Segoe UI"',
          "sans-serif",
        ],
        mono: [
          '"JetBrains Mono"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          "Consolas",
          "monospace",
        ],
      },
      boxShadow: {
        card: "0 1px 2px rgba(11, 63, 74, 0.05), 0 1px 3px rgba(11, 63, 74, 0.04)",
        "card-hover":
          "0 12px 28px -8px rgba(11, 63, 74, 0.14), 0 4px 10px -4px rgba(217, 107, 39, 0.10)",
      },
    },
  },
  plugins: [],
};

export default config;
