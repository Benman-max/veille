import os
import urllib.request
import urllib.parse
import asyncio
from playwright.async_api import async_playwright

TOKEN = os.environ.get('TELEGRAM_TOKEN')
CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')
URL = "https://candidate.ins-cameroun.cm/candidater/liste-offre"

def envoyer_telegram(message):
    if not TOKEN or not CHAT_ID:
        print("❌ Erreur : Token ou Chat ID manquant dans les secrets GitHub.")
        return
    texte = urllib.parse.quote(message)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage?chat_id={CHAT_ID}&text={texte}&parse_mode=Markdown"
    try:
        urllib.request.urlopen(url)
        print("✅ Message Telegram envoyé avec succès.")
    except Exception as e:
        print(f"❌ Erreur Telegram: {e}")

async def main():
    print("Démarrage du test de connexion...")
    
    # 1. On envoie un message de test immédiatement au début
    envoyer_telegram("🤖 *Test de démarrage* : Le script GitHub Actions a bien démarré et tente de se connecter à Telegram.")
    
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        
        print("Chargement de la page de l'INS...")
        try:
            await page.goto(URL, wait_until="networkidle", timeout=60000) 
            await page.wait_for_timeout(5000) 
            
            # On sauvegarde le HTML pour analyse
            html_content = await page.content()
            with open("page_debug.html", "w", encoding="utf-8") as f:
                f.write(html_content)
            print("Code source sauvegardé dans page_debug.html")

            titres = await page.locator(".card-title").all_inner_texts()
            titres = [t.strip() for t in titres if t.strip()]
            
            if titres:
                print(f"✅ {len(titres)} offres trouvées.")
                message = f"✅ *Succès !* J'ai trouvé {len(titres)} offres.\n\nVoici la première :\n- {titres[0]}"
                envoyer_telegram(message)
            else:
                print("❌ Aucune offre trouvée avec '.card-title'.")
                envoyer_telegram("⚠️ *Résultat du test* : La page a été chargée, mais je n'ai trouvé aucune offre avec la classe `.card-title`.")
                
        except Exception as e:
            print(f"Erreur lors du chargement : {e}")
            envoyer_telegram(f"❌ *Erreur de chargement* : Le script n'a pas pu lire la page.\nDétail : {e}")
            
        finally:
            await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
