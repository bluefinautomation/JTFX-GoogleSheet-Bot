import asyncio
import json
import os
import pickle
from datetime import datetime

import discord
import gspread
import stripe
from decouple import config
from discord.ext import commands
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from oauth2client.service_account import ServiceAccountCredentials
from quart import Quart, jsonify, request

# Initialize Quart app
app = Quart(__name__)

# Stripe API keys
stripe.api_key = config('STRIPE_API_KEY')
webhook_secret = config('STRIPE_WEBHOOK_KEY')

# Paths to credentials and token file
TOKEN_PATH = 'token.pickle'
CREDENTIALS_PATH = './client_secret.json'

# Google Sheets setup
SCOPES = ['https://www.googleapis.com/auth/spreadsheets', 'https://www.googleapis.com/auth/drive']

def authenticate_gspread():
    creds = None
    if os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, 'rb') as token:
            creds = pickle.load(token)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_PATH, 'wb') as token:
            pickle.dump(creds, token)
    return creds

creds = authenticate_gspread()
client = gspread.authorize(creds)
sheet = client.open("ReformFXSubSheet").sheet1

def add_data_to_sheet(data):
    print(f"Adding data to sheet: {data}")
    sheet.append_row(data)

def update_data_in_sheet(discord_username, status):
    print(f"Updating data in sheet for Discord Username {discord_username} to status {status}")
    cell = sheet.find(discord_username)
    if cell:
        sheet.update_cell(cell.row, 7, status)
    else:
        print(f"Discord Username {discord_username} not found in sheet.")

async def get_discord_username(discord_id):
    user = await bot.fetch_user(discord_id)
    return f"{user.name}#{user.discriminator}"

intents = discord.Intents.default()
intents.members = True
intents.presences = True
intents.guilds = True
intents.message_content = True

bot = commands.Bot(command_prefix='$', intents=intents)

@bot.event
async def on_message(message):
    if isinstance(message.channel, discord.DMChannel):
        if message.content.lower() == '$subscribe':
            try:
                checkout_session = stripe.checkout.Session.create(
                    payment_method_types=['card'],
                    line_items=[{
                        'price': 'price_1RvcKWDt39UfBCOTBhjn5p8k',  # Replace with your actual price ID
                        'quantity': 1,
                    }],
                    mode='subscription',
                    success_url='https://discord.com/',  # Replace with your actual success URL
                    cancel_url='https://your-cancel-url.com/cancel',  # Replace with your actual cancel URL
                    client_reference_id=str(message.author.id),
                    subscription_data={
                        'metadata': {
                            'discord_id': str(message.author.id)
                        }
                    }
                )
                await message.author.send(f'Click here to subscribe: {checkout_session.url}')
                print(f"Sent subscription link to {message.author.name}")
            except Exception as e:
                print(f"Error sending subscription link: {e}")
        elif message.content.lower() == '$cancel':
            discord_id = str(message.author.id)
            print(f"Received cancel command from {message.author.name}")
            try:
                subscriptions = stripe.Subscription.list(limit=100)
                for subscription in subscriptions.auto_paging_iter():
                    if subscription.metadata.get('discord_id') == discord_id:
                        stripe.Subscription.modify(
                            subscription.id,
                            cancel_at_period_end=True
                        )
                        await message.author.send('Your subscription will not renew. You will retain access until the end of your current billing period.')
                        print(f"Set subscription to cancel at period end for {message.author.name}")
                        discord_username = await get_discord_username(discord_id)
                        update_data_in_sheet(discord_username, 'Cancel at Period End')
                        break
                else:
                    await message.author.send('No active subscription found.')
                    print(f"No active subscription found for {message.author.name}")
            except Exception as e:
                await message.author.send(f'Error canceling subscription renewal: {e}')
                print(f"Error setting subscription to cancel at period end for {message.author.name}: {e}")

async def add_role_to_member(guild_id, user_id, role_id):
    print(f"Attempting to add role {role_id} to user {user_id} in guild {guild_id}")
    guild = bot.get_guild(guild_id)
    role = guild.get_role(role_id)
    member = guild.get_member(user_id)
    if guild is None:
        print(f"Guild not found for ID: {guild_id}")
    if role is None:
        print(f"Role not found for ID: {role_id}")
    if member is None:
        print(f"Member not found for ID: {user_id}")
    if member and role:
        await member.add_roles(role)
        print(f"Added role {role.name} to {member.display_name}")
    else:
        print(f"Failed to add role {role_id} to {user_id}")

async def remove_role_from_member(guild_id, user_id, role_id):
    print(f"Attempting to remove role {role_id} from user {user_id} in guild {guild_id}")
    guild = bot.get_guild(guild_id)
    role = guild.get_role(role_id)
    member = guild.get_member(user_id)
    if guild is None:
        print(f"Guild not found for ID: {guild_id}")
    if role is None:
        print(f"Role not found for ID: {role_id}")
    if member is None:
        print(f"Member not found for ID: {user_id}")
    if member and role:
        await member.remove_roles(role)
        print(f"Removed role {role.name} from {member.display_name}")
    else:
        print(f"Failed to remove role {role_id} from {user_id}")

@bot.event
async def on_ready():
    print(f'We have logged in as {bot.user}')
    await bot.change_presence(activity=discord.Game(name="Managing Subscriptions"))

@app.route('/')
async def index():
    return 'Welcome to the ReformFX bot'

@app.route('/webhook', methods=['POST'])
async def stripe_webhook():
    payload = await request.get_data(as_text=True)
    sig_header = request.headers.get('Stripe-Signature')
    print(f"Received webhook event. Payload: {payload}")
    print(f"Signature Header: {sig_header}")

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, webhook_secret
        )
    except ValueError as e:
        print(f"Webhook construct event ValueError: {e}")
        return jsonify({'error': str(e)}), 400
    except stripe.error.SignatureVerificationError as e:
        print(f"Webhook construct event SignatureVerificationError: {e}")
        return jsonify({'error': str(e)}), 400

    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        subscription_id = session.get('subscription')
        print(f"Subscription ID: {subscription_id}")
        if subscription_id:
            subscription = stripe.Subscription.retrieve(subscription_id)
            discord_id = subscription['metadata'].get('discord_id', None)
            print(f"Discord ID from Subscription Metadata: {discord_id}")

            if discord_id:
                guild_id = int(config('DISCORD_GUILD_ID'))
                role_id = int(config('DISCORD_PREMIUM_ROLE_ID'))
                await add_role_to_member(guild_id, int(discord_id), role_id)
            else:
                print("No Discord ID found in subscription metadata.")

    elif event['type'] == 'invoice.payment_succeeded':
        invoice = event['data']['object']
        customer_id = invoice['customer']
        customer = stripe.Customer.retrieve(customer_id)
        customer_email = customer['email']
        amount_paid = invoice['amount_paid']
        subscription_id = invoice.get('subscription')
        print(f"Subscription ID: {subscription_id}")
        if subscription_id:
            subscription = stripe.Subscription.retrieve(subscription_id)
            discord_id = subscription['metadata'].get('discord_id', None)
            print(f"Discord ID from Subscription Metadata: {discord_id}")
        else:
            discord_id = None
            print("No subscription ID found in invoice.")

        print(f"Customer Email: {customer_email}, Amount Paid: {amount_paid}, Discord ID: {discord_id}")

        if discord_id:
            guild_id = int(config('DISCORD_GUILD_ID'))
            role_id = int(config('DISCORD_PREMIUM_ROLE_ID'))
            await add_role_to_member(guild_id, int(discord_id), role_id)
        else:
            print("No Discord ID found in subscription metadata.")

    elif event['type'] == 'customer.subscription.created':
        subscription = event['data']['object']
        customer_id = subscription['customer']
        customer = stripe.Customer.retrieve(customer_id)
        discord_id = subscription['metadata'].get('discord_id', None)

        print(f"Customer Email: {customer['email']}, Discord ID: {discord_id}")

        if discord_id:
            guild_id = int(config('DISCORD_GUILD_ID'))
            role_id = int(config('DISCORD_PREMIUM_ROLE_ID'))
            await add_role_to_member(guild_id, int(discord_id), role_id)

            customer_name = customer['name'] if 'name' in customer else 'N/A'
            next_billing_date = datetime.fromtimestamp(subscription['current_period_end']).strftime('%Y-%m-%d')

            discord_username = await get_discord_username(int(discord_id))

            cell = sheet.find(discord_username)
            if cell:
                sheet.update_cell(cell.row, 7, 'Active')
            else:
                add_data_to_sheet([customer_name, customer['email'], discord_username, datetime.now().strftime('%Y-%m-%d'), next_billing_date, 'Subscription', 'Active'])
        else:
            print("No Discord ID found in subscription metadata.")

    elif event['type'] == 'customer.subscription.deleted':
        subscription = event['data']['object']
        customer_id = subscription['customer']
        customer = stripe.Customer.retrieve(customer_id)
        discord_id = subscription['metadata'].get('discord_id', None)

        print(f"Customer Email: {customer['email']}, Discord ID: {discord_id}")

        if discord_id:
            guild_id = int(config('DISCORD_GUILD_ID'))
            role_id = int(config('DISCORD_PREMIUM_ROLE_ID'))
            await remove_role_from_member(guild_id, int(discord_id), role_id)

            discord_username = await get_discord_username(int(discord_id))
            update_data_in_sheet(discord_username, 'Cancelled')
        else:
            print("No Discord ID found in subscription metadata.")

    elif event['type'] == 'invoice.payment_failed':
        invoice = event['data']['object']
        customer_id = invoice['customer']
        customer = stripe.Customer.retrieve(customer_id)
        discord_id = customer['metadata'].get('discord_id', None)

        print(f"Customer Email: {customer['email']}, Discord ID: {discord_id}")

        if discord_id:
            guild_id = int(config('DISCORD_GUILD_ID'))
            role_id = int(config('DISCORD_PREMIUM_ROLE_ID'))
            await remove_role_from_member(guild_id, int(discord_id), role_id)

            discord_username = await get_discord_username(int(discord_id))
            update_data_in_sheet(discord_username, 'Payment Failed')
        else:
            print("No Discord ID found in customer metadata.")

    return '', 200

async def run():
    import os
    port = int(os.environ.get("PORT", 5000))
    bot_task = asyncio.create_task(bot.start(config('DISCORD_TOKEN')))
    quart_task = asyncio.create_task(app.run_task(host='0.0.0.0', port=port))
    await asyncio.gather(bot_task, quart_task)

if __name__ == '__main__':
    asyncio.run(run())
