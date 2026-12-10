import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useState,
} from "react";

type Language = "ru" | "en";
type Message = readonly [ru: string, en: string];
const Locale = createContext<Language>("ru");

export function useText() {
  const language = useContext(Locale);
  return ([ru, en]: Message) => (language === "ru" ? ru : en);
}

export function useLanguage() {
  const [language, setLanguage] = useState<Language>(() =>
    localStorage.getItem("agentcore-language") === "en" ? "en" : "ru",
  );
  useEffect(() => {
    document.documentElement.lang = language;
    localStorage.setItem("agentcore-language", language);
  }, [language]);
  return { language, setLanguage };
}

export function LocaleProvider({
  language,
  children,
}: {
  language: Language;
  children: ReactNode;
}) {
  return <Locale.Provider value={language}>{children}</Locale.Provider>;
}
