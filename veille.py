import os
import urllib.request
import urllib.parse
import asyncio
import json
import datetime
import time
import psutil
from playwright.async_api import async_playwright

TOKEN = os.environ.get('TELEGRAM_TOKEN')
CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')
URL = "https://candidate.ins-cameroun.cm/candidater/liste-offre"
FICHIER_SUIVI = "suivi_offres.json"

def envoyer_telegram(message):
    if not TOKEN or not CHAT_ID:
        return
    texte = urllib.parse.quote(message)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage?chat_id={CHAT_ID}&text={texte}&parse_mode=Markdown"
    try:
        urllib.request.urlopen(url)
        print("✅ Message Telegram envoyé.")
    except Exception as e:
        print(f"❌ Erreur Telegram: {e}")

def get_system_info(temps_execution, taille_html):
    # Récupération de l'utilisation mémoire (en Mo)
    process = psutil.Process(os.getpid())
    mem_mb = process.memory_info().rss / 1024 / 1024
    cpu_percent = psutil.cpu_percent()
    
    # Heure exacte
    heure = datetime.datetime.now().strftime("%H:%M:%S")
    
    infos = (
        f"⚙️ *Rapport d'exécution*\n"
        f"🕒 Heure : {heure}\n"
        f"⏱️ Temps : {temps_execution:.2f} sec\n"
        f"📦 Taille page : {taille_html / 1024:.2f} Ko\n"
        f"🧠 Mémoire : {mem_mb:.1f} Mo\n"
        f"💻 CPU : {cpu_percent}%"
    )
    return infos

async def main():
    debut_execution = time.time()
    maintenant = datetime.datetime.utcnow() + datetime.timedelta(hours=1)
    heure_actuelle = maintenant.hour
    
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        
        try:
            # Mesure du temps de chargement
            debut_chargement = time.time()
            await page.goto(URL, wait_until="networkidle", timeout=60000) 
            await page.wait_for_timeout(3000) 
            
            html_content = await page.content()
            taille_html = len(html_content)
            
            titres = await page.locator(".card-title").all_inner_texts()
            titres = [t.strip() for t in titres if t.strip()]
            
            temps_execution = time.time() - debut_execution
            
            # --- GESTION DES DONNÉES ---
            suivi = {}
            if os.path.exists(FICHIER_SUIVI):
                with open(FICHIER_SUIVI, 'r') as f:
                    suivi = json.load(f)
            
            nouvelles_offres = []
            offres_rappels = []
            
            for titre in titres:
                if titre not in suivi:
                    suivi[titre] = {
                        "date_decouverte": maintenant.isoformat(),
                        "dernier_rappel": maintenant.isoformat(),
                        "rappels_effectues": 0
                    }
                    nouvelles_offres.append(titre)
                else:
                    date_decouverte = datetime.datetime.fromisoformat(suivi[titre]["date_decouverte"])
                    dernier_rappel = datetime.datetime.fromisoformat(suivi[titre]["dernier_rappel"])
                    jours_ecoules = (maintenant - date_decouverte).days
                    
                    if jours_ecoules < 3 and suivi[titre]["rappels_effectues"] < 3:
                        if (maintenant - dernier_rappel).total_seconds() >= 10800:
                            offres_rappels.append(titre)
                            suivi[titre]["dernier_rappel"] = maintenant.isoformat()
                            suivi[titre]["rappels_effectues"] += 1

            # --- LOGIQUE DES MESSAGES ---
            
            # 1. Si nouvelles offres : Alerte instantanée
            if nouvelles_offres:
                msg = "🚨 *NOUVELLE OFFRE DÉTECTÉE !*\n\n"
                msg += "\n".join([f"• {o}" for o in nouvelles_offres])
                envoyer_telegram(msg)
            
            # 2. Si offres à rappeler
            elif offres_rappels:
                msg = "⏰ *RAPPEL : Offres toujours disponibles*\n\n"
                msg += "\n".join([f"• {o}" for o in offres_rappels])
                envoyer_telegram(msg)
                
            # 3. Si c'est l'heure du rapport (17h ou 21h)
            if heure_actuelle in [17, 21]:
                rapport_sys = get_system_info(temps_execution, taille_html)
                
                if titres:
                    msg = f"📊 *Rapport quotidien ({heure_actuelle}h)*\n\n"
                    msg += f"Il y a actuellement {len(titres)} offre(s) en ligne :\n"
                    msg += "\n".join([f"• {t}" for t in titres])
                else:
                    msg = "📊 *Rapport quotidien* : Aucune offre n'est disponible sur le site actuellement.\n"
                
                # On ajoute le rapport système à la fin du message
                msg += f"\n\n--- \n{rapport_sys}"
                envoyer_telegram(msg)
            
            # Sauvegarde du suivi
            with open(FICHIER_SUIVI, 'w') as f:
                json.dump(suivi, f, indent=4)
                
        except Exception as e:
            print(f"Erreur : {e}")
            
        finally:
            await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
