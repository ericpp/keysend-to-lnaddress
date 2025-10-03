#!/usr/bin/env python3
"""
Lightning address to keysend resolver
Finds lightning addresses in podcast feeds and resolves them to keysend addresses
Only attempts keysend resolution for providers that support it (Getalby and Fountain)
"""

import json
import re
import requests
from typing import Set, Dict, Optional, Any
import time
import os
import sys

# Providers that support keysend resolution
KEYSEND_PROVIDERS = {
    'getalby.com',
    'fountain.fm'
}

# File paths for caching resolved addresses
NODE_MAPPING_FILE = 'node_to_addresses_mapping.json'


def clear_cache():
    """Clear cache files (useful for starting fresh)"""
    cache_files = [NODE_MAPPING_FILE]
    removed_count = 0
    for file_path in cache_files:
        if os.path.exists(file_path):
            os.remove(file_path)
            print(f"Removed {file_path}")
            removed_count += 1

    if removed_count > 0:
        print("Cache cleared - next run will resolve all addresses from scratch")
    else:
        print("No cache files found")

def load_json_file(file_path: str, description: str) -> dict:
    """Generic function to load JSON file"""
    if not os.path.exists(file_path):
        return {}

    try:
        with open(file_path, 'r') as f:
            return json.load(f)
    except (json.JSONDecodeError, FileNotFoundError) as e:
        print(f"Could not load {description}: {e}")
        return {}

def save_json_file(file_path: str, data: dict):
    """Generic function to save JSON file"""
    with open(file_path, 'w') as f:
        json.dump(data, f, indent=2)

def fetch_feeds_data(url: str, start_at: int = None) -> dict:
    """Fetch JSON data from the API endpoint with optional start_at parameter"""
    try:
        # Add start_at parameter if provided
        if start_at is not None:
            separator = '&' if '?' in url else '?'
            url += f"{separator}start_at={start_at}"
        print(url)
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
        }

        response = requests.get(url, headers=headers)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        print(f"Error fetching data: {e}")
        return {}

def is_lightning_address(text: str) -> bool:
    """Check if a string is a valid lightning address"""
    if not text or not isinstance(text, str):
        return False

    pattern = r'^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, text.strip()))

def parse_lightning_address(address: str) -> tuple:
    """Parse lightning address into username and domain"""
    if not is_lightning_address(address):
        return None, None

    username, domain = address.strip().split('@', 1)
    return username, domain

def supports_keysend(domain: str) -> bool:
    """Check if the domain supports keysend resolution"""
    return domain.lower() in KEYSEND_PROVIDERS

def resolve_keysend_address(lightning_address: str) -> Optional[Dict[str, Any]]:
    """
    Resolve a lightning address to its keysend information using .well-known endpoint
    Only attempts resolution for supported providers (Getalby and Fountain)

    Args:
        lightning_address: Lightning address in format user@domain.com

    Returns:
        Dictionary with keysend information or None if resolution fails/not supported
    """
    username, domain = parse_lightning_address(lightning_address)
    if not username or not domain:
        return None

    # Only attempt resolution for supported providers
    if not supports_keysend(domain):
        return {
            'lightning_address': lightning_address,
            'keysend_supported': False,
            'reason': f'Provider {domain} does not support keysend resolution'
        }

    # Construct the .well-known/keysend URL (username should be lowercase)
    keysend_url = f"https://{domain}/.well-known/keysend/{username.lower()}"

    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'application/json'
        }

        response = requests.get(keysend_url, headers=headers, timeout=10)
        response.raise_for_status()

        keysend_data = response.json()

        # Add the original lightning address and resolution URL for reference
        keysend_data['lightning_address'] = lightning_address
        keysend_data['keysend_url'] = keysend_url
        keysend_data['keysend_supported'] = True

        return keysend_data

    except requests.RequestException as e:
        return {
            'lightning_address': lightning_address,
            'keysend_supported': False,
            'reason': f'Failed to resolve: {str(e)}'
        }
    except json.JSONDecodeError as e:
        return {
            'lightning_address': lightning_address,
            'keysend_supported': False,
            'reason': f'Invalid JSON response: {str(e)}'
        }

def extract_lightning_addresses_from_feed(feed: Dict[str, Any]) -> Set[str]:
    """Extract lightning addresses from feed destinations"""
    lightning_addresses = set()

    # Check if feed has value field with destinations
    value = feed.get('value')
    if not value or not isinstance(value, dict):
        return lightning_addresses

    feed_destinations = value.get('destinations', [])
    if not isinstance(feed_destinations, list):
        return lightning_addresses

    for dest in feed_destinations:
        if not isinstance(dest, dict):
            continue

        # Check both 'name' and 'address' fields for lightning addresses
        name = dest.get('name', '')
        address = dest.get('address', '')

        # Check if name field contains a lightning address
        if is_lightning_address(name):
            lightning_addresses.add(name.strip())

        # Check if address field contains a lightning address
        if is_lightning_address(address):
            lightning_addresses.add(address.strip())

        # Check if the address is the pubkey of fountain.fm
        if not lightning_addresses and address == "03b6f613e88bd874177c28c6ad83b3baba43c4c656f56be1f8df84669556054b79" and name:
            clean_username = ''.join(c.lower() for c in name if c.isalnum())
            lightning_addresses.add(f"{clean_username}@fountain.fm")

        # Check if this is a GetAlby address if custom key = 696969
        custom_key = dest.get('customKey', '')
        if not lightning_addresses and custom_key == '696969' and name:
            clean_username = ''.join(c.lower() for c in name if c.isalnum())
            lightning_addresses.add(f"{clean_username}@getalby.com")

    return lightning_addresses

def get_lightning_addresses_with_keysend(api_url: str, max_feeds: int = None, start_at: int = None) -> Dict[str, Dict[str, Any]]:
    """
    Find lightning addresses in feeds and resolve them to keysend addresses
    Uses .well-known/keysend endpoint for resolution
    Processes each page immediately after fetching for better memory efficiency

    Args:
        api_url: URL to fetch feeds from
        max_feeds: Maximum number of feeds to analyze (None = no limit)
        start_at: Starting ID for pagination (None = start from beginning)

    Returns:
        Dictionary mapping lightning addresses to their keysend information
    """
    # Load existing node mapping to get already processed addresses
    existing_node_mapping = load_json_file(NODE_MAPPING_FILE, "existing node mapping")
    already_processed = set()

    # Extract all lightning addresses from existing node mapping
    for pubkey, custom_keys in existing_node_mapping.items():
        for custom_key, custom_values in custom_keys.items():
            if custom_key == 'no_custom_data':
                for address in custom_values.get('addresses', []):
                    already_processed.add(address)
            else:
                for custom_value, addresses in custom_values.items():
                    for address in addresses:
                        already_processed.add(address)

    print(f"Found {len(already_processed)} already processed addresses in existing mapping")

    # Load existing cache
    lightning_to_keysend_mapping = {}

    print(f"Fetching feeds from {api_url}...")
    if start_at is not None:
        print(f"Starting from ID: {start_at}")

    all_lightning_addresses = set()
    processed_feeds = 0
    current_start_at = start_at
    page_count = 0
    batch_size = 100

    # Fetch and process each page immediately
    while True:
        page_count += 1
        start_msg = "initial" if current_start_at is None else f"start_at: {current_start_at}"
        print(f"\n--- Fetching page {page_count} ({start_msg}) ---")

        data = fetch_feeds_data(api_url, current_start_at)

        if not data or 'feeds' not in data:
            print("No more feeds data found")
            break

        feeds = data['feeds']
        if not feeds:
            print("No more pages available")
            break

        print(f"Page {page_count}: {len(feeds)} feeds")

        # Process feeds from this page immediately
        for feed in feeds:
            feed_title = feed.get('title', 'Unknown')

            # Extract lightning addresses from this feed
            lightning_addresses = extract_lightning_addresses_from_feed(feed)

            if lightning_addresses:
                print(f"Found {len(lightning_addresses)} lightning address(es) in: {feed_title}")
                all_lightning_addresses.update(lightning_addresses)

            processed_feeds += 1

            # Save progress every batch_size feeds
            if processed_feeds % batch_size == 0:
                print(f"\n--- Resolving addresses after {processed_feeds} feeds ---")
                # Resolve all discovered addresses so far
                for address in all_lightning_addresses:
                    if address not in lightning_to_keysend_mapping and address not in already_processed:
                        print(f"Resolving: {address}")
                        result = resolve_keysend_address(address)
                        if result and result.get('keysend_supported'):
                            username, domain = parse_lightning_address(address)
                            lightning_to_keysend_mapping[address] = {
                                'pubkey': result.get('pubkey'),
                                'customData': result.get('customData', []),
                                'provider': domain
                            }
                        else:
                            reason = result.get('reason', 'Unknown') if result else 'Failed to resolve'
                            print(f"  ⚠️  Could not resolve: {reason}")
                            # Mark as attempted to avoid retrying
                            lightning_to_keysend_mapping[address] = {
                                'pubkey': None,
                                'customData': [],
                                'provider': 'failed',
                                'reason': reason
                            }
                    # elif address in already_processed:
                    #     print(f"Skipping already processed: {address}")

                new_resolved = len([k for k, v in lightning_to_keysend_mapping.items() if v.get('pubkey')])
                skipped = len([addr for addr in all_lightning_addresses if addr in already_processed])
                print(f"Progress - {processed_feeds} feeds processed, {new_resolved} new addresses resolved, {skipped} already processed")

        # Get ID from last feed for next page
        current_start_at = feeds[-1].get('id', 0) + 1
        print(f"Next page will start at: {current_start_at}")

        # Be respectful to the API
        time.sleep(1)

    print(f"\n--- Final resolution pass ---")
    # Final pass to resolve any remaining addresses
    for address in all_lightning_addresses:
        if address not in lightning_to_keysend_mapping and address not in already_processed:
            print(f"Resolving: {address}")
            result = resolve_keysend_address(address)
            if result and result.get('keysend_supported'):
                username, domain = parse_lightning_address(address)
                lightning_to_keysend_mapping[address] = {
                    'pubkey': result.get('pubkey'),
                    'customData': result.get('customData', []),
                    'provider': domain
                }
            else:
                reason = result.get('reason', 'Unknown') if result else 'Failed to resolve'
                print(f"  ⚠️  Could not resolve: {reason}")
                # Mark as attempted to avoid retrying
                lightning_to_keysend_mapping[address] = {
                    'pubkey': None,
                    'customData': [],
                    'provider': 'failed',
                    'reason': reason
                }
        # elif address in already_processed:
        #     print(f"Skipping already processed: {address}")

    new_resolved = len([k for k, v in lightning_to_keysend_mapping.items() if v.get('pubkey')])
    skipped = len([addr for addr in all_lightning_addresses if addr in already_processed])

    print(f"\nFetched and processed {page_count} pages, {processed_feeds} feeds")
    print(f"Total unique lightning addresses found: {len(all_lightning_addresses)}")
    print(f"New addresses resolved: {new_resolved}")
    print(f"Addresses already processed (skipped): {skipped}")

    return lightning_to_keysend_mapping

def create_node_mapping(lightning_to_keysend_mapping: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Dict[str, list]]]:
    """Create node-based mapping from lightning address mapping"""
    # Load existing node mapping to merge with new data
    node_mapping = load_json_file(NODE_MAPPING_FILE, "existing node mapping")

    for lightning_address, keysend_info in lightning_to_keysend_mapping.items():
        pubkey = keysend_info.get('pubkey')
        if not pubkey:
            continue

        custom_data = keysend_info.get('customData', [])

        # Initialize node if not exists
        if pubkey not in node_mapping:
            node_mapping[pubkey] = {}

        # If no custom data, add to a special "no_custom_data" category
        if not custom_data:
            if 'no_custom_data' not in node_mapping[pubkey]:
                node_mapping[pubkey]['no_custom_data'] = {}
            if 'addresses' not in node_mapping[pubkey]['no_custom_data']:
                node_mapping[pubkey]['no_custom_data']['addresses'] = []

            # Add lightning address to the list if not already present
            if lightning_address not in node_mapping[pubkey]['no_custom_data']['addresses']:
                node_mapping[pubkey]['no_custom_data']['addresses'].append(lightning_address)
        else:
            # Process custom data
            for custom_item in custom_data:
                custom_key = custom_item.get('customKey')
                custom_value = custom_item.get('customValue')

                if custom_key and custom_value:
                    # Initialize custom key if not exists
                    if custom_key not in node_mapping[pubkey]:
                        node_mapping[pubkey][custom_key] = {}

                    # Initialize custom value if not exists
                    if custom_value not in node_mapping[pubkey][custom_key]:
                        node_mapping[pubkey][custom_key][custom_value] = []

                    # Add lightning address to the list
                    if lightning_address not in node_mapping[pubkey][custom_key][custom_value]:
                        node_mapping[pubkey][custom_key][custom_value].append(lightning_address)

    return node_mapping


def print_results(mapping: Dict[str, Dict[str, Any]]):
    """Print formatted results and create node-based mapping"""
    print(f"\n{'='*80}")
    print(f"LIGHTNING ADDRESS TO KEYSEND MAPPING")
    print('='*80)

    print(f"Total mappings: {len(mapping)}")

    # Create and save node mapping
    print(f"\n--- Creating node-based mapping ---")
    node_mapping = create_node_mapping(mapping)
    save_json_file(NODE_MAPPING_FILE, node_mapping)
    print(f"Node mapping saved to: {NODE_MAPPING_FILE}")

    # Print node mapping summary
    print(f"\nNode mapping summary:")
    for pubkey, custom_keys in node_mapping.items():
        print(f"  {pubkey[:20]}...")
        for custom_key, custom_values in custom_keys.items():
            if custom_key == 'no_custom_data':
                print(f"    {custom_key}: {len(custom_values['addresses'])} addresses")
            else:
                for custom_value, addresses in custom_values.items():
                    print(f"    {custom_key}: {custom_value} -> {len(addresses)} addresses")

def main():
    """Main function"""
    api_url = "https://podcastindex.org/api/podcasts/bytag?podcast-value&max=1000"

    # Find lightning addresses and resolve them to keysend addresses
    mapping = get_lightning_addresses_with_keysend(api_url, max_feeds=None, start_at=1)

    # Print results
    print_results(mapping)

    return mapping

if __name__ == "__main__":
    # Check for command line arguments
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if arg == "--clear-cache":
            clear_cache()
            sys.exit(0)
        elif arg == "--help":
            print("Usage:")
            print("  python keysend_resolver.py              # Run normally with caching")
            print("  python keysend_resolver.py --clear-cache # Clear all cache files")
            print("  python keysend_resolver.py --help        # Show this help")
            sys.exit(0)

    results = main()
