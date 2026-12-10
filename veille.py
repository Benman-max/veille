import os
import urllib.request
import urllib.parse
import asyncio
import json
import datetime
import time
import traceback
from zoneinfo import ZoneInfo
from playwright.async_api import async_playwright

TOKEN = os.environ.get('TELEGRAM_TOKEN')
CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')
URL = "https://candidate.ins-cameroun.cm/candidater/liste-offre"
FICHIER_SUIVI = "suivi_offres.json"
FUSEAU = ZoneInfo("Africa/Douala") # Gestion native du fuseau horaire

def envoyer_telegram(message):
    """Envoie un message et vérifie que Telegram a bien répondu."""
    if not TOKEN or not CHAT_ID:
        print("❌ Token ou Chat ID manquant.")
        return False
    
    texte = urllib.parse.quote(message)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage?chat_id={CHAT_ID}&text={texte}&parse_mode=Markdown"
    try:
        # On vérifie la réponse HTTP de Telegram
        with urllib.request.urlopen(url) as response:
            if response.status == 200:
                print("✅ Message Telegram envoyé.")
                return True
            else:
                print(f"⚠️ Telegram a répondu avec le code {response.status}")
                return False
    except Exception as e:
        print(f"❌ Erreur réseau Telegram: {e}")
        return False

def charger_suivi():
    """Charge le JSON. S'il est corrompu ou vide, il le recrée proprement."""
    if os.path.exists(FICHIER_SUIVI):
        try:
            with open(FICHIER_SUIVI, 'r') as f:
                contenu = f.read()
                if not contenu.strip():
                    return {}
                return json.loads(contenu)
        except json.JSONDecodeError:
            print("⚠️ Fichier JSON corrompu. Réinitialisation.")
            return {}
    return {}

async def main():
    debut_execution = time.time()
    maintenant = datetime.datetime.now(FUSEAU)
    heure_actuelle = maintenant.hour
    
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            
            await page.goto(URL, wait_until="networkidle", timeout=60000) 
            await page.wait_for_timeout(3000) 
            
            html_content = await page.content()
            taille_html = len(html_content)
            
            # On récupère les titres ET les liens si possible (Amélioration)
            elements = await page.locator(".card-title").all()
            offres_actuelles = []
            for el in elements:
                texte = await el.inner_text()
                if texte.strip():
                    offres_actuelles.append(texte.strip())
            
            temps_execution = time.time() - debut_execution
            
            suivi = charger_suivi()
            
            nouvelles_offres = []
            offres_rappels = []
            
            for titre in offres_actuelles:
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
            
            # 1. Alerte Nouvelles Offres (Séparée)
            if nouvelles_offres:
                msg = "🚨 *NOUVELLE OFFRE DÉTECTÉE !*\n\n"
                msg += "\n".join([f"• {o}" for o in nouvelles_offres])
                envoyer_telegram(msg)
            
            # 2. Rappels (Séparés)
            if offres_rappels:
                msg = "⏰ *RAPPEL : Offres toujours disponibles*\n\n"
                msg += "\n".join([f"• {o}" for o in offres_rappels])
                envoyer_telegram(msg)
                
            # 3. Rapport quotidien (Déclenché à 17h ou 21h)
            if heure_actuelle in [17, 21]:
                rapport_sys = (
                    f"⚙️ *Rapport de monitoring*\n"
                    f"🕒 Heure : {maintenant.strftime('%H:%M:%S')}\n"
                    f"⏱️ Temps : {temps_execution:.2f} sec\n"
                    f"📦 Taille : {taille_html / 1024:.2f} Ko"
                )
                
                if offres_actuelles:
                    msg = f"📊 *Rapport quotidien ({heure_actuelle}h)*\n"
                    msg += f"Il y a {len(offres_actuelles)} offre(s) en ligne.\n"
                else:
                    msg = f"📊 *Rapport quotidien ({heure_actuelle}h)*\nAucune offre en ligne.\n"
                
                msg += f"\n---\n{rapport_sys}"
                envoyer_telegram(msg)
            
            # Sauvegarde sécurisée
            with open(FICHIER_SUIVI, 'w') as f:
                json.dump(suivi, f, indent=4)
                
    except Exception as e:
        # NOUVEAU : Envoi d'une alerte en cas de plantage
        erreur_msg = f"🚨 *ALERTE : Le script a planté !*\n\nErreur : {str(e)}"
        envoyer_telegram(erreur_msg)
        print(traceback.format_exc())
        raise e # Relance l'erreur pour que GitHub la voit

if __name__ == "__main__":
    asyncio.run(main())
