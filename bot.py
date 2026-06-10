"""
PlayWithoutLimits - Discord License Bot
Env vars required:
  DISCORD_TOKEN  - bot token from Discord Developer Portal
  API_URL        - https://YOUR-PROJECT.up.railway.app
  BOT_SECRET     - same as server BOT_SECRET
  GUILD_ID       - your Discord server ID (for instant slash command sync)
  ADMIN_ROLE_ID  - role ID allowed to use commands (optional, admins always can)
"""
import os, aiohttp, asyncio, logging
from dotenv import load_dotenv
load_dotenv()
from datetime import datetime, timezone
import discord
from discord import app_commands

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DISCORD_TOKEN  = os.environ.get("DISCORD_TOKEN")
API_URL        = os.environ.get("API_URL",       "http://localhost:5000").rstrip("/")
BOT_SECRET     = os.environ.get("BOT_SECRET",    "CHANGE_ME_BOT_SECRET")
GUILD_ID       = int(os.environ.get("GUILD_ID",  "0"))
ADMIN_ROLE_ID  = int(os.environ.get("ADMIN_ROLE_ID", "0"))

# ─────────────────────────────── Durations ────────────────────────────
DURATIONS = {
    "1jour":    1,
    "1semaine": 7,
    "1mois":    30,
    "3mois":    90,
    "avie":     None
}

DURATION_LABELS = {
    "1jour":    "1 day",
    "1semaine": "1 week",
    "1mois":    "1 month",
    "3mois":    "3 months",
    "avie":     "Lifetime"
}

# ─────────────────────────────── Bot setup ────────────────────────────
intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree   = app_commands.CommandTree(client)

# ─────────────────────────────── API helper ───────────────────────────
async def api(endpoint: str, data: dict) -> dict:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{API_URL}/api/v1/{endpoint}",
                json=data,
                headers={"X-Bot-Secret": BOT_SECRET},
                timeout=aiohttp.ClientTimeout(total=60)  # Render cold start ~30-50s
            ) as resp:
                try:
                    return await resp.json()
                except Exception:
                    return {"error": f"http_{resp.status}"}
    except aiohttp.ClientConnectorError as e:
        logging.error(f"API unreachable ({endpoint}): {e}")
        return {"error": f"serveur_injoignable: {e}"}
    except asyncio.TimeoutError:
        logging.error(f"API timeout ({endpoint})")
        return {"error": "timeout_serveur"}
    except Exception as e:
        logging.error(f"API error ({endpoint}): {e}")
        return {"error": str(e)}

# ─────────────────────────────── Auth check ───────────────────────────
def is_admin(member: discord.Member) -> bool:
    if member.guild_permissions.administrator:
        return True
    if ADMIN_ROLE_ID and any(r.id == ADMIN_ROLE_ID for r in member.roles):
        return True
    return False

def fmt_expiry(expires_at) -> str:
    if expires_at is None:
        return "**Lifetime**"
    return f"<t:{int(expires_at)}:F> · <t:{int(expires_at)}:R>"

# ──────────────────────────────── Commands ────────────────────────────

@tree.command(name="genkey", description="Génère une licence pour un utilisateur")
@app_commands.describe(
    user="L'utilisateur Discord à qui envoyer la clé",
    duree="Durée de la licence"
)
@app_commands.choices(duree=[
    app_commands.Choice(name="1 jour",    value="1jour"),
    app_commands.Choice(name="1 semaine", value="1semaine"),
    app_commands.Choice(name="1 mois",    value="1mois"),
    app_commands.Choice(name="3 mois",    value="3mois"),
    app_commands.Choice(name="À vie",     value="avie"),
])
async def genkey(interaction: discord.Interaction, user: discord.Member, duree: app_commands.Choice[str]):
    if not is_admin(interaction.user):
        await interaction.response.send_message("❌ Permission refusée.", ephemeral=True); return

    await interaction.response.defer(ephemeral=True)

    result = await api("generate", {
        "discord_user_id":  str(user.id),
        "discord_username": f"{user.name}",
        "duration_days":    DURATIONS[duree.value]
    })

    if "error" in result:
        await interaction.followup.send(f"❌ Erreur serveur: `{result['error']}`", ephemeral=True); return

    key        = result["key"]
    expires_at = result.get("expires_at")
    label      = DURATION_LABELS[duree.value]

    # DM to user — premium, minimalist
    dm_embed = discord.Embed(
        color=0x1EBEFF,
        timestamp=datetime.now(timezone.utc)
    )
    dm_embed.set_author(name="PlayWithoutLimits  ·  Premium Access")
    dm_embed.title = "Access Granted"
    dm_embed.description = (
        f"```ini\n[ {key} ]\n```\n"
        f"**Plan** · {label}\n"
        f"**Expires** · {fmt_expiry(expires_at)}\n"
        "​"
    )
    dm_embed.add_field(
        name="Terms of Use",
        value=(
            "› Personal key — do not share.\n"
            "› Bound to your machine on first login.\n"
            "› Need to change PC → reach an admin."
        ),
        inline=False
    )
    dm_embed.set_footer(text="Keep this key safe.")

    dm_status = "✅ Key sent in DM"
    try:
        await user.send(embed=dm_embed)
    except discord.Forbidden:
        dm_status = "⚠️ DMs closed — key generated but not sent"

    await interaction.followup.send(
        f"✅ License generated for {user.mention}\n"
        f"Duration: **{label}** | Expires: {fmt_expiry(expires_at)}\n"
        f"{dm_status}",
        ephemeral=True
    )


@tree.command(name="revokekey", description="Révoque la licence d'un utilisateur")
@app_commands.describe(user="L'utilisateur à révoquer")
async def revokekey(interaction: discord.Interaction, user: discord.Member):
    if not is_admin(interaction.user):
        await interaction.response.send_message("❌ Permission refusée.", ephemeral=True); return

    await interaction.response.defer(ephemeral=True)
    result = await api("revoke", {"discord_user_id": str(user.id)})

    if result.get("error") == "not_found":
        await interaction.followup.send(f"❌ Aucune licence active pour {user.mention}", ephemeral=True); return
    if "error" in result:
        await interaction.followup.send(f"❌ Erreur: `{result['error']}`", ephemeral=True); return

    await interaction.followup.send(f"✅ Licence révoquée pour {user.mention}", ephemeral=True)
    try:
        await user.send("🚫 Your **PlayWithoutLimits** license has been revoked. Contact an admin for more info.")
    except discord.Forbidden:
        pass


@tree.command(name="checkkey", description="Vérifie la licence d'un utilisateur")
@app_commands.describe(user="L'utilisateur à vérifier")
async def checkkey(interaction: discord.Interaction, user: discord.Member):
    if not is_admin(interaction.user):
        await interaction.response.send_message("❌ Permission refusée.", ephemeral=True); return

    await interaction.response.defer(ephemeral=True)
    result = await api("check", {"discord_user_id": str(user.id)})

    if not result.get("found"):
        await interaction.followup.send(f"❌ Aucune licence trouvée pour {user.mention}", ephemeral=True); return

    now = int(datetime.now(timezone.utc).timestamp())
    expires_at = result.get("expires_at")
    is_expired = expires_at and expires_at < now

    embed = discord.Embed(
        title=f"🔍 Licence de {user.display_name}",
        color=0x00c851 if (result["is_active"] and not is_expired) else 0xff4444
    )
    embed.add_field(name="Statut",      value="✅ Active" if (result["is_active"] and not is_expired) else "❌ Inactive/Expirée", inline=True)
    embed.add_field(name="HWID lié",    value="✅ Oui" if result["hwid_bound"] else "⏳ Non (jamais connecté)", inline=True)
    embed.add_field(name="Expiration",  value=fmt_expiry(expires_at),           inline=False)
    embed.add_field(name="Créé le",     value=f"<t:{result['created_at']}:f>",  inline=True)

    await interaction.followup.send(embed=embed, ephemeral=True)


@tree.command(name="resethwid", description="Réinitialise le HWID (changement de PC)")
@app_commands.describe(user="L'utilisateur dont réinitialiser le HWID")
async def resethwid(interaction: discord.Interaction, user: discord.Member):
    if not is_admin(interaction.user):
        await interaction.response.send_message("❌ Permission refusée.", ephemeral=True); return

    await interaction.response.defer(ephemeral=True)
    result = await api("reset_hwid", {"discord_user_id": str(user.id)})

    if result.get("error") == "not_found":
        await interaction.followup.send(f"❌ Aucune licence active pour {user.mention}", ephemeral=True); return
    if "error" in result:
        await interaction.followup.send(f"❌ Erreur: `{result['error']}`", ephemeral=True); return

    await interaction.followup.send(f"✅ HWID réinitialisé pour {user.mention}", ephemeral=True)
    try:
        await user.send("ℹ️ Ton HWID **PlayWithoutLimits** a été réinitialisé. Tu peux te connecter depuis un nouveau PC.")
    except discord.Forbidden:
        pass


@tree.command(name="listkeys", description="Liste toutes les licences actives")
async def listkeys(interaction: discord.Interaction):
    if not is_admin(interaction.user):
        await interaction.response.send_message("❌ Permission refusée.", ephemeral=True); return

    await interaction.response.defer(ephemeral=True)
    result = await api("list_active", {})

    if isinstance(result, list) and len(result) == 0:
        await interaction.followup.send("Aucune licence active.", ephemeral=True); return
    if not isinstance(result, list):
        await interaction.followup.send(f"❌ Erreur: `{result}`", ephemeral=True); return

    lines = []
    for r in result[:20]:
        exp   = f"<t:{r['expires_at']}:R>" if r["expires_at"] else "∞"
        bound = "✅" if r["bound"] else "⏳"
        lines.append(f"{bound} **{r['discord_username']}** — {exp}")

    total = len(result)
    text  = "\n".join(lines)
    if total > 20:
        text += f"\n... et {total - 20} autres"

    embed = discord.Embed(title=f"🗝️ Licences actives ({total})", description=text, color=0x0090ff)
    await interaction.followup.send(embed=embed, ephemeral=True)


# ─────────────────────────────── Global error handler ─────────────────
@tree.error
async def on_tree_error(interaction: discord.Interaction, error):
    logging.error(f"Command error: {error}", exc_info=error)
    msg = f"❌ Erreur interne : `{error}`"
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(msg, ephemeral=True)
        else:
            await interaction.followup.send(msg, ephemeral=True)
    except Exception:
        pass

# ─────────────────────────────── Events ───────────────────────────────
@client.event
async def on_ready():
    if GUILD_ID:
        guild = discord.Object(id=GUILD_ID)
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
        logging.info(f"Slash commands synced to guild {GUILD_ID}")
    else:
        await tree.sync()
        logging.info("Slash commands synced globally (may take up to 1h)")
    logging.info(f"Bot connecté : {client.user} (ID: {client.user.id})")
    # Démarre keepalive API server (anti cold-start Render free tier)
    client.loop.create_task(keepalive_loop())

async def keepalive_loop():
    """Ping le license server toutes les 3 min -> jamais > 15min idle -> no cold-start.
    Tourne tant que le bot est connecte (= 24/7 si bot hebergé)."""
    await asyncio.sleep(5)  # laisse le bot finir son boot
    url = f"{API_URL}/api/v1/validate"
    headers = {"User-Agent": "PWL-Keepalive/1.0"}
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                async with session.get(url, headers=headers,
                                       timeout=aiohttp.ClientTimeout(total=45)) as resp:
                    logging.info(f"keepalive ping → {resp.status}")
            except Exception as e:
                logging.warning(f"keepalive ping fail: {e}")
            await asyncio.sleep(180)  # 3 min

# ───────────────────────────────── Run ────────────────────────────────
if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN manquant dans les variables d'environnement")

client.run(DISCORD_TOKEN)
