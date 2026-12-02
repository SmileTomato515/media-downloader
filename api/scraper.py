import requests
import cloudscraper
from bs4 import BeautifulSoup
import json
import os
import re
import shutil
import tempfile
import time
import sys
import yt_dlp

# Constants
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
MOBILE_USER_AGENT = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Mobile Safari/537.36'

def get_html(url, mobile=False, cookies=None):
    # Use cloudscraper to bypass some bot detection
    scraper = cloudscraper.create_scraper(
        browser={
            'browser': 'chrome',
            'platform': 'android' if mobile else 'windows',
            'desktop': not mobile
        }
    )

    headers = {
        'User-Agent': MOBILE_USER_AGENT if mobile else USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1',
    }
    
    # Add cookies if provided (format: "name1=value1; name2=value2")
    if cookies:
        headers['Cookie'] = cookies
    
    try:
        response = scraper.get(url, headers=headers, timeout=15)
        
        # Precise login wall check: only the dedicated login page has this title
        if "Login • Instagram" in response.text or "login_required" in response.text:
            print(f"WARNING: Login wall detected for {url}")
            
        response.raise_for_status()
        return response.text
    except Exception as e:
        print(f"Error fetching {url}: {e}")
        return None

def find_key(obj, key):
    """Recursively find a key in a nested dictionary/list."""
    if isinstance(obj, dict):
        if key in obj: return obj[key]
        for k, v in obj.items():
            res = find_key(v, key)
            if res: return res
    elif isinstance(obj, list):
        for item in obj:
            res = find_key(item, key)
            if res: return res
    return None

def extract_media_from_node(node):
    """Extract best-quality media from an IG media node (image_versions2 or video_versions)."""
    if node.get('video_versions'):
        versions = node['video_versions']
        # Sort by resolution when available, else take first (highest quality)
        try:
            best = sorted(versions, key=lambda x: x.get('width', 0) * x.get('height', 0), reverse=True)[0]
        except Exception:
            best = versions[0]
        return {'type': 'video', 'url': best['url'],
                'width': best.get('width'), 'height': best.get('height')}
    if node.get('image_versions2'):
        candidates = node['image_versions2'].get('candidates', [])
        if not candidates:
            return {}
        # candidates[0] is always the highest-quality (original) in the new IG format
        # (no pWxH size restriction in its stp parameter)
        best = candidates[0]
        return {'type': 'image', 'url': best['url'],
                'width': node.get('original_width'), 'height': node.get('original_height')}
    return {}

def parse_instagram(url, cookies=None):
    print(f"Parsing Instagram: {url}")
    html = get_html(url, cookies=cookies)
    if not html: return None
    
    result = {'type': 'instagram', 'url': url, 'media': []}
    soup = BeautifulSoup(html, 'lxml')
    
    # Early login wall detection
    title_tag = soup.find('title')
    if title_tag and 'Login' in (title_tag.get_text() or ''):
        result['error'] = 'Instagram requires login. Please provide cookies in Advanced Options.'
        return result

    # Method 1: Try all application/json scripts first (highest quality)
    json_scripts = soup.find_all('script', type='application/json')
    for script in json_scripts:
        if not script.string or len(script.string) < 500:
            continue
        try:
            data = json.loads(script.string)
            
            # Look for carousel
            carousel = find_key(data, 'carousel_media')
            if carousel and isinstance(carousel, list):
                for child in carousel:
                    m = extract_media_from_node(child)
                    if m: result['media'].append(m)
                if result['media']:
                    print(f"  -> JSON script: found {len(result['media'])} media items")
                    return result
            
            # Look for single media with high resolution
            image_versions = find_key(data, 'image_versions2')
            video_versions = find_key(data, 'video_versions')
            
            if image_versions or video_versions:
                def find_media_nodes(obj, acc):
                    if isinstance(obj, dict):
                        # Check if it's a media node with original_height or high width
                        if 'image_versions2' in obj:
                            candidates = obj['image_versions2'].get('candidates', [])
                            if candidates and candidates[0].get('width', 0) > 500:
                                if obj not in acc:  # Avoid duplicates
                                    acc.append(obj)
                                return
                        elif 'video_versions' in obj:
                            if obj not in acc:
                                acc.append(obj)
                            return
                        for v in obj.values():
                            find_media_nodes(v, acc)
                    elif isinstance(obj, list):
                        for item in obj:
                            find_media_nodes(item, acc)
                
                nodes = []
                find_media_nodes(data, nodes)
                if nodes:
                    for node in nodes[:10]:  # Limit to first 10 to avoid profile pics
                        m = extract_media_from_node(node)
                        if m and m not in result['media']:
                            result['media'].append(m)
                    if result['media']:
                        print(f"  -> JSON script: found {len(result['media'])} media items")
                        return result
        except Exception:
            continue

    # Method 2: Legacy text search in regular scripts (contains image_versions2 as text)
    all_scripts = soup.find_all('script')
    for script in all_scripts:
        if not script.string or 'image_versions2' not in script.string:
            continue
        try:
            data = json.loads(script.string)
        except Exception:
            continue
        try:
            carousel = find_key(data, 'carousel_media')
            if carousel and isinstance(carousel, list):
                for child in carousel:
                    m = extract_media_from_node(child)
                    if m: result['media'].append(m)
            else:
                def find_media_nodes(obj, acc):
                    if isinstance(obj, dict):
                        if 'image_versions2' in obj and 'original_height' in obj:
                            acc.append(obj)
                            return
                        for v in obj.values():
                            find_media_nodes(v, acc)
                    elif isinstance(obj, list):
                        for item in obj:
                            find_media_nodes(item, acc)
                nodes = []
                find_media_nodes(data, nodes)
                if nodes:
                    m = extract_media_from_node(nodes[0])
                    if m: result['media'].append(m)
            if result['media']:
                print(f"  -> Text search: found {len(result['media'])} media items")
                return result
        except Exception as e:
            continue

    # Method 3: xdt_api legacy format
    for script in all_scripts:
        if script.string and 'xdt_api__v1__media__shortcode__web_info' in script.string:
            try:
                match = re.search(r'({.*"xdt_api__v1__media__shortcode__web_info".*})', script.string, re.DOTALL)
                if match:
                    data = json.loads(match.group(1))
                    media_info = find_key(data, 'xdt_api__v1__media__shortcode__web_info')
                    if media_info and 'items' in media_info:
                        item = media_info['items'][0]
                        if item.get('carousel_media'):
                            for child in item['carousel_media']:
                                m = extract_media_from_node(child)
                                if m: result['media'].append(m)
                        else:
                            m = extract_media_from_node(item)
                            if m: result['media'].append(m)
                        if result['media']:
                            print(f"  -> xdt_api: found {len(result['media'])} media items")
                            return result
            except Exception:
                continue

    # Method 4: Fallback to OG tags (usually low quality thumbnail)
    print("  -> Fallback to OG tags (may be low quality)")
    og_video = soup.find('meta', property='og:video')
    og_image = soup.find('meta', property='og:image')
    
    if og_video:
        result['media'].append({'type': 'video', 'url': og_video['content']})
    elif og_image:
        img_url = og_image.get('content', '')
        # ponytail: scontent-* CDNs serve user photos; static CDNs serve logos/placeholders
        if 'scontent' in img_url or '.fbcdn.net' in img_url:
            result['media'].append({'type': 'image', 'url': img_url})
        else:
            print(f"  -> OG image looks like a placeholder, skipping: {img_url[:80]}")
            result['error'] = 'Could not extract media. This post may require login – provide your Instagram cookies in Advanced Options.'
        
    return result

def parse_facebook(url, cookies=None):
    print(f"Parsing Facebook: {url}")
    # Use desktop user agent for RelayPrefetchedStreamCache
    html = get_html(url, mobile=False, cookies=cookies)
    if not html: return None

    result = {'type': 'facebook', 'url': url, 'media': []}
    soup = BeautifulSoup(html, 'lxml')
    
    # 1. Try RelayPrefetchedStreamCache (New FB Video Structure)
    scripts = soup.find_all('script')
    for script in scripts:
        if script.string and 'RelayPrefetchedStreamCache' in script.string:
            try:
                # Extract the JSON-like structure
                # It's usually inside require(...) or just a JSON object
                # We'll try to find the video data directly using regex on the script content
                # looking for "playable_url_quality_hd" or "playable_url"
                
                hd_match = re.search(r'"playable_url_quality_hd":"([^"]+)"', script.string)
                sd_match = re.search(r'"playable_url":"([^"]+)"', script.string)
                
                # New patterns for browser_native_url
                native_hd_match = re.search(r'"browser_native_hd_url":"([^"]+)"', script.string)
                native_sd_match = re.search(r'"browser_native_sd_url":"([^"]+)"', script.string)
                
                # Collect candidates
                hd_url = None
                sd_url = None
                
                if hd_match: hd_url = hd_match.group(1)
                elif native_hd_match: hd_url = native_hd_match.group(1)
                
                if sd_match: sd_url = sd_match.group(1)
                elif native_sd_match: sd_url = native_sd_match.group(1)
                
                # Add Video (Prioritize HD)
                if hd_url:
                    clean_url = hd_url.replace('\\/', '/')
                    if not any(x['url'] == clean_url for x in result['media']):
                        result['media'].append({'type': 'video', 'quality': 'hd', 'url': clean_url})
                elif sd_url:
                    clean_url = sd_url.replace('\\/', '/')
                    if not any(x['url'] == clean_url for x in result['media']):
                        result['media'].append({'type': 'video', 'quality': 'sd', 'url': clean_url})

                # Extract Images (Look for "image":{...} with width > 500)
                image_matches = re.finditer(r'"image":\s*\{[^}]+\}', script.string)
                for m in image_matches:
                    content = m.group(0)
                    if '"uri":' in content and '"width":' in content:
                        try:
                            w_match = re.search(r'"width":(\d+)', content)
                            uri_match = re.search(r'"uri":"([^"]+)"', content)
                            if w_match and uri_match:
                                width = int(w_match.group(1))
                                if width > 500:
                                    img_url = uri_match.group(1).replace('\\/', '/')
                                    # Avoid duplicates
                                    if not any(x['url'] == img_url for x in result['media']):
                                        result['media'].append({'type': 'image', 'url': img_url})
                        except:
                            pass
                        
            except Exception as e:
                print(f"FB Relay error: {e}")

    if result['media']:
        return result

    # 2. Fallback to Mobile Parsing (Old method)
    print("  -> Fallback to Mobile Parsing")
    html_mobile = get_html(url, mobile=True, cookies=cookies)
    if html_mobile:
        soup_mobile = BeautifulSoup(html_mobile, 'lxml')
        
        # Video Regex
        hd_src = re.search(r'"hd_src":"([^"]+)"', html_mobile)
        sd_src = re.search(r'"sd_src":"([^"]+)"', html_mobile)
        
        if hd_src:
            result['media'].append({'type': 'video', 'quality': 'hd', 'url': hd_src.group(1).replace('\\/', '/')})
        elif sd_src:
            result['media'].append({'type': 'video', 'quality': 'sd', 'url': sd_src.group(1).replace('\\/', '/')})
            
        # Images
        if not result['media']:
            divs = soup_mobile.find_all('div', attrs={'data-ploi': True})
            for div in divs:
                url = div['data-ploi']
                if not any(x['url'] == url for x in result['media']):
                    result['media'].append({'type': 'image', 'url': url})

    return result

def parse_threads(url, cookies=None):
    print(f"Parsing Threads: {url}")
    html = get_html(url, cookies=cookies)
    if not html: return None
    
    result = {'type': 'threads', 'url': url, 'media': []}
    soup = BeautifulSoup(html, 'lxml')
    
    # Extract Shortcode - support both /post/, /t/, and /share/ formats
    shortcode_match = re.search(r'/(?:post|t|share)/([^/?]+)', url)
    target_shortcode = shortcode_match.group(1) if shortcode_match else None
    
    # ponytail: /share/ links redirect to the real post, extract actual shortcode from canonical URL
    if '/share/' in url:
        canonical = soup.find('link', rel='canonical')
        if canonical:
            canonical_url = canonical.get('href', '')
            # If canonical points to homepage, the share link is invalid
            if canonical_url in ['https://www.threads.com/', 'https://www.threads.com']:
                print(f"  -> Invalid /share/ link (canonical is homepage)")
                return result
            canonical_match = re.search(r'/post/([^/?]+)', canonical_url)
            if canonical_match:
                target_shortcode = canonical_match.group(1)
                print(f"  -> Resolved /share/ to shortcode: {target_shortcode}")
    
    # Helper to extract from a post node
    def extract_threads_media(node):
        if not node or not isinstance(node, dict):
            return []
        media_list = []
        
        # Check for Carousel
        if node.get('carousel_media'):
            for item in node['carousel_media']:
                media_list.extend(extract_threads_media(item))
            return media_list

        # Check for Video
        if node.get('video_versions'):
            videos = [v for v in node['video_versions'] if isinstance(v, dict) and v.get('url')]
            if videos:
                best_video = sorted(videos, key=lambda x: (x.get('width') or 0) * (x.get('height') or 0), reverse=True)[0]
                media_list.append({'type': 'video', 'url': best_video['url'], 'width': best_video.get('width'), 'height': best_video.get('height')})
            return media_list
        
        # Check for Image
        if node.get('image_versions2'):
            candidates = node['image_versions2'].get('candidates', [])
            if candidates:
                # candidates[0] is highest quality
                best_image = candidates[0]
                media_list.append({'type': 'image', 'url': best_image['url'], 'width': best_image.get('width'), 'height': best_image.get('height')})
            return media_list
            
        return media_list

    # 1. Try to find the exact post by shortcode first (most accurate)
    if target_shortcode:
        scripts = soup.find_all('script', type='application/json')
        for script in scripts:
            if not script.string or len(script.string) < 1000:
                continue
            try:
                data = json.loads(script.string)
                
                # Find post node with matching code
                def find_post_by_code(obj, code):
                    if isinstance(obj, dict):
                        if obj.get('code') == code:
                            return obj
                        for v in obj.values():
                            result = find_post_by_code(v, code)
                            if result:
                                return result
                    elif isinstance(obj, list):
                        for item in obj:
                            result = find_post_by_code(item, code)
                            if result:
                                return result
                    return None
                
                post_node = find_post_by_code(data, target_shortcode)
                
                if post_node:
                    # ponytail: prioritize direct media over carousel (avoids picking up recommended content)
                    if post_node.get('video_versions') or post_node.get('image_versions2'):
                        # Single media post (image or video)
                        extracted = extract_threads_media(post_node)
                        if extracted:
                            result['media'].extend(extracted)
                            print(f"  -> Found {len(result['media'])} media items (direct)")
                            return result
                    if post_node.get('carousel_media'):
                        # Carousel post
                        for item in post_node['carousel_media']:
                            extracted = extract_threads_media(item)
                            result['media'].extend(extracted)
                        if result['media']:
                            print(f"  -> Found {len(result['media'])} media items (carousel)")
                            return result
                    # Check linked_inline_media or quoted/reposted post inside text_post_app_info
                    tpai = post_node.get('text_post_app_info') or {}
                    inline_media = tpai.get('linked_inline_media')
                    if inline_media:
                        extracted = extract_threads_media(inline_media)
                        if extracted:
                            result['media'].extend(extracted)
                            print(f"  -> Found {len(result['media'])} media items (linked_inline_media)")
                            return result
                    share_info = tpai.get('share_info') or {}
                    for nested_key in ('quoted_post', 'quoted_attachment_post', 'reposted_post', 'reposted_attachment_post'):
                        nested_post = share_info.get(nested_key)
                        if nested_post:
                            extracted = extract_threads_media(nested_post)
                            if not extracted:
                                nested_inline = (nested_post.get('text_post_app_info') or {}).get('linked_inline_media')
                                if nested_inline:
                                    extracted = extract_threads_media(nested_inline)
                            if extracted:
                                result['media'].extend(extracted)
                                print(f"  -> Found {len(result['media'])} media items ({nested_key})")
                                return result
                            
            except Exception:
                continue
        
        # ponytail: if we have a specific shortcode but couldn't find it, don't fallback to guessing
        # The URL explicitly specified a post that doesn't exist or was deleted
        print(f"  -> Post with shortcode '{target_shortcode}' not found (html_len={len(html)}, scripts={len(scripts)}, code_in_html={target_shortcode in html}, vv_in_html={'video_versions' in html}, mp4_in_html={'.mp4' in html})")
        return result
    
    # 2. Fallback: collect all carousels and prioritize video-heavy ones (only when no shortcode specified)
    scripts = soup.find_all('script', type='application/json')
    
    # ponytail: collect all carousels first, prioritize video-heavy ones
    all_carousels = []
    
    for script in scripts:
        if not script.string or len(script.string) < 1000:
            continue
        try:
            data = json.loads(script.string)
            
            # Find ALL carousels in this script
            def find_all_carousels(obj, acc):
                if isinstance(obj, dict):
                    if 'carousel_media' in obj and isinstance(obj['carousel_media'], list):
                        if len(obj['carousel_media']) > 0:
                            acc.append(obj['carousel_media'])
                    for v in obj.values():
                        find_all_carousels(v, acc)
                elif isinstance(obj, list):
                    for item in obj:
                        find_all_carousels(item, acc)
            
            carousels = []
            find_all_carousels(data, carousels)
            all_carousels.extend(carousels)
                        
        except Exception:
            continue
    
    # Process carousels: prioritize ones with videos
    if all_carousels:
        # Score each carousel: videos = 10 points, images = 1 point
        scored_carousels = []
        for carousel in all_carousels:
            score = 0
            video_count = 0
            for item in carousel:
                if item.get('video_versions'):
                    score += 10
                    video_count += 1
                elif item.get('image_versions2'):
                    score += 1
            scored_carousels.append((score, video_count, len(carousel), carousel))
        
        # Sort by score (desc), then video count (desc), then total items (desc)
        scored_carousels.sort(reverse=True)
        
        # Use the highest-scored carousel
        if scored_carousels:
            best_carousel = scored_carousels[0][3]
            for item in best_carousel:
                extracted = extract_threads_media(item)
                result['media'].extend(extracted)
            if result['media']:
                print(f"  -> Found {len(result['media'])} media items")
                return result
    
    # 2. Try single media (no carousel)
    for script in scripts:
        if not script.string or len(script.string) < 1000:
            continue
        try:
            data = json.loads(script.string)
            
            image_versions = find_key(data, 'image_versions2')
            video_versions = find_key(data, 'video_versions')
            
            if image_versions or video_versions:
                def find_media_nodes(obj, acc):
                    if isinstance(obj, dict):
                        if ('image_versions2' in obj or 'video_versions' in obj):
                            if obj.get('image_versions2'):
                                candidates = obj['image_versions2'].get('candidates', [])
                                if candidates and candidates[0].get('width', 0) > 500:
                                    acc.append(obj)
                                    return
                            elif obj.get('video_versions'):
                                acc.append(obj)
                                return
                        for v in obj.values():
                            find_media_nodes(v, acc)
                    elif isinstance(obj, list):
                        for item in obj:
                            find_media_nodes(item, acc)
                
                nodes = []
                find_media_nodes(data, nodes)
                if nodes:
                    extracted = extract_threads_media(nodes[0])
                    result['media'].extend(extracted)
                    if result['media']:
                        print(f"  -> Found {len(result['media'])} media items")
                        return result
                        
        except Exception as e:
            continue

    # 2. Fallback to OG (usually low quality thumbnail)
    if not result['media']:
        print("  -> Fallback to OG tags (may be low quality)")
        og_video = soup.find('meta', property='og:video')
        og_image = soup.find('meta', property='og:image')
        
        if og_video:
            result['media'].append({'type': 'video', 'url': og_video['content']})
        elif og_image:
            # ponytail: OG image is often a placeholder/thumbnail, not original
            result['media'].append({'type': 'image', 'url': og_image['content']})
        
    return result

def parse_xiutaku(url, cookies=None):
    """Parse xiutaku.com photo gallery pages, handling pagination."""
    print(f"Parsing Xiutaku: {url}")
    
    # Normalize URL: remove trailing slash, strip existing page params for base URL
    url = url.rstrip('/')
    base_url = re.sub(r'\?page=\d+', '', url)
    
    result = {'type': 'xiutaku', 'url': url, 'media': []}
    
    # Fetch the first page to determine total pages
    html = get_html(base_url, cookies=cookies)
    if not html:
        return result
    
    soup = BeautifulSoup(html, 'lxml')
    
    # Extract title for metadata
    title_tag = soup.find('title')
    if title_tag:
        result['title'] = title_tag.get_text(strip=True)
    
    # Determine total page count from pagination links
    total_pages = 1
    pagination = soup.find('nav', class_='pagination')
    if pagination:
        page_links = pagination.find_all('a', class_='pagination-link')
        for link in page_links:
            try:
                page_num = int(link.get_text(strip=True))
                if page_num > total_pages:
                    total_pages = page_num
            except (ValueError, TypeError):
                continue
    
    print(f"  -> Found {total_pages} page(s)")
    
    # Extract images from each page
    seen_urls = set()
    
    for page in range(1, total_pages + 1):
        if page == 1:
            page_html = html  # Already fetched
        else:
            page_url = f"{base_url}?page={page}"
            print(f"  -> Fetching page {page}: {page_url}")
            page_html = get_html(page_url, cookies=cookies)
            if not page_html:
                print(f"  -> Failed to fetch page {page}")
                continue
        
        page_soup = BeautifulSoup(page_html, 'lxml')
        
        # Find article content area
        article = page_soup.find('div', class_='article-fulltext')
        if not article:
            # Fallback: search entire page
            article = page_soup
        
        # Extract all img tags with .jpg URLs from i.xiutaku.com
        imgs = article.find_all('img')
        for img in imgs:
            src = img.get('src', '')
            if src and 'i.xiutaku.com' in src and src.endswith('.jpg'):
                if src not in seen_urls:
                    seen_urls.add(src)
                    result['media'].append({
                        'type': 'image',
                        'url': src,
                        'width': img.get('width'),
                        'height': img.get('height')
                    })
        
        # Small delay between pages to be polite
        if page < total_pages:
            time.sleep(0.5)
    
    print(f"  -> Total images found: {len(result['media'])}")
    return result


def _normalize_x_image_url(img_url: str) -> str:
    """Ensure pbs.twimg.com/media URLs request the original image resolution."""
    if 'pbs.twimg.com/media/' not in img_url:
        return img_url
    if re.search(r'([?&])name=[^&]+', img_url):
        return re.sub(r'([?&])name=[^&]+', r'\1name=orig', img_url)
    separator = '&' if '?' in img_url else '?'
    return f"{img_url}{separator}name=orig"


def _pick_best_mp4(items, filter_key, filter_val):
    """Return the highest-bitrate MP4 URL from a list of video variant dicts."""
    mp4s = [
        item for item in (items or [])
        if isinstance(item, dict) and item.get(filter_key) == filter_val and item.get('url')
    ]
    if not mp4s:
        return None
    best = max(mp4s, key=lambda item: item.get('bitrate') or 0)
    return best['url']


def _extract_fxtwitter_media(media_obj):
    """Extract normalized image and video entries from an FxTwitter media dict."""
    if not isinstance(media_obj, dict):
        return []
    items = media_obj.get('all')
    if not items:
        items = (media_obj.get('photos') or []) + (media_obj.get('videos') or [])

    extracted = []
    seen_urls = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        media_type = item.get('type')
        entry = None
        if media_type in ('photo', 'image') and item.get('url'):
            entry = {
                'type': 'image',
                'url': _normalize_x_image_url(item['url']),
                'width': item.get('width'),
                'height': item.get('height'),
            }
        elif media_type in ('video', 'gif'):
            best_url = (
                _pick_best_mp4(item.get('variants'), 'content_type', 'video/mp4')
                or _pick_best_mp4(item.get('formats'), 'container', 'mp4')
                or item.get('url')
            )
            if best_url:
                entry = {
                    'type': 'video',
                    'url': best_url,
                    'width': item.get('width'),
                    'height': item.get('height'),
                }
        if entry and entry['url'] not in seen_urls:
            seen_urls.add(entry['url'])
            extracted.append(entry)
    return extracted


def _extract_syndication_media(data):
    """Extract normalized image and video entries from Twitter syndication JSON."""
    extracted = []
    seen_urls = set()
    for item in data.get('mediaDetails') or []:
        if not isinstance(item, dict):
            continue
        media_type = item.get('type')
        entry = None
        orig_info = item.get('original_info') or {}
        if media_type == 'photo' and item.get('media_url_https'):
            entry = {
                'type': 'image',
                'url': _normalize_x_image_url(item['media_url_https']),
                'width': orig_info.get('width'),
                'height': orig_info.get('height'),
            }
        elif media_type in ('video', 'animated_gif'):
            variants = (item.get('video_info') or {}).get('variants') or []
            best_url = _pick_best_mp4(variants, 'content_type', 'video/mp4')
            if best_url:
                entry = {
                    'type': 'video',
                    'url': best_url,
                    'width': orig_info.get('width'),
                    'height': orig_info.get('height'),
                }
        if entry and entry['url'] not in seen_urls:
            seen_urls.add(entry['url'])
            extracted.append(entry)
    return extracted


def parse_x(url, cookies=None):
    """Parse X (Twitter) tweet URLs for photos, videos, and GIFs."""
    print(f"Parsing X/Twitter: {url}")
    result = {'type': 'x', 'url': url, 'media': []}

    match = re.search(r'/status(?:es)?/(\d+)', url)
    if not match:
        result['error'] = 'Invalid X/Twitter URL. Please provide a valid tweet link.'
        return result

    tweet_id = match.group(1)
    fx_not_found = False
    fx_should_fallback = False

    try:
        resp = requests.get(
            f'https://api.fxtwitter.com/i/status/{tweet_id}',
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
            timeout=15,
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get('code') == 404:
                fx_not_found = True
                fx_should_fallback = True
            else:
                tweet = data.get('tweet') or {}
                media = _extract_fxtwitter_media(tweet.get('media') or {})
                if not media:
                    quote = tweet.get('quote') or {}
                    media = _extract_fxtwitter_media(quote.get('media') or {})
                result['media'] = media
                if result['media'] or tweet:
                    print(f"  -> FxTwitter: found {len(result['media'])} media items")
                    return result
                fx_should_fallback = True
        else:
            if resp.status_code == 404:
                fx_not_found = True
            fx_should_fallback = True
    except Exception as e:
        print(f"FxTwitter error for {url}: {e}")
        fx_should_fallback = True

    if fx_should_fallback:
        try:
            synd_resp = requests.get(
                f'https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&token=a',
                headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
                timeout=15,
            )
            if synd_resp.status_code == 200:
                synd_data = synd_resp.json()
                if synd_data.get('mediaDetails'):
                    result['media'] = _extract_syndication_media(synd_data)
                    if result['media']:
                        print(f"  -> Syndication fallback: found {len(result['media'])} media items")
                        return result
        except Exception as e:
            print(f"Syndication fallback error for {url}: {e}")

    if fx_not_found:
        result['error'] = 'Tweet not found, deleted, or from a private account.'
    else:
        result['error'] = 'Failed to fetch tweet from X/Twitter.'
    return result


YOUTUBE_AUDIO_QUALITIES = [
    {'bitrate': '320', 'label': '320 kbps (高音質)'},
    {'bitrate': '192', 'label': '192 kbps (標準)'},
    {'bitrate': '128', 'label': '128 kbps (省空間)'},
]


def _write_temp_youtube_cookies(cookies: str) -> str:
    """Convert browser header-style cookies into a temporary Netscape cookie file."""
    lines = ['# Netscape HTTP Cookie File']
    for pair in cookies.split(';'):
        pair = pair.strip()
        if '=' not in pair:
            continue
        name, value = pair.split('=', 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        lines.append(f".youtube.com\tTRUE\t/\tTRUE\t0\t{name}\t{value}")

    fd, path = tempfile.mkstemp(prefix='yt_cookies_', suffix='.txt')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return path


def _sanitize_filename(name: str, fallback: str) -> str:
    """Sanitize a media title into a safe single-segment filename stem."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', name or '')
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' .')
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip(' .')
    return cleaned or fallback


def _detect_js_runtimes() -> dict:
    """Detect available JavaScript runtimes for yt-dlp YouTube challenge solving."""
    runtimes = {}
    if shutil.which('deno'):
        runtimes['deno'] = {}
    if shutil.which('node'):
        runtimes['node'] = {}
    return runtimes


def _format_youtube_quality_label(height: int) -> str:
    """Return a human-readable quality label for a YouTube video height."""
    labels = {
        2160: '2160p (4K)',
        1440: '1440p (2K)',
        1080: '1080p (Full HD)',
        720: '720p (HD)',
    }
    return labels.get(height, f'{height}p')


def parse_youtube(url, cookies=None):
    """Extract YouTube metadata and available video/audio quality options."""
    print(f"Parsing YouTube: {url}")
    result = {
        'type': 'youtube',
        'url': url,
        'title': '',
        'thumbnail': '',
        'duration': None,
        'uploader': '',
        'media': [],
        'qualities': [],
        'audio_qualities': list(YOUTUBE_AUDIO_QUALITIES),
    }

    cookie_file = None
    try:
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'skip_download': True,
            'noplaylist': True,
        }
        js_runtimes = _detect_js_runtimes()
        if js_runtimes:
            ydl_opts['js_runtimes'] = js_runtimes
        if cookies:
            cookie_file = _write_temp_youtube_cookies(cookies)
            ydl_opts['cookiefile'] = cookie_file

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if not info:
            result['error'] = 'Failed to fetch video info from YouTube.'
            return result

        result['title'] = info.get('title') or 'YouTube Video'
        result['thumbnail'] = info.get('thumbnail') or ''
        result['duration'] = info.get('duration')
        result['uploader'] = info.get('uploader') or info.get('channel') or ''

        heights = set()
        for fmt_item in info.get('formats') or []:
            vcodec = fmt_item.get('vcodec')
            height = fmt_item.get('height')
            if vcodec and vcodec != 'none' and isinstance(height, int) and height >= 144:
                heights.add(height)

        if not heights and isinstance(info.get('height'), int) and info['height'] >= 144:
            heights.add(info['height'])

        result['qualities'] = [
            {'height': h, 'label': _format_youtube_quality_label(h)}
            for h in sorted(heights, reverse=True)
        ]
        print(f"  -> YouTube: '{result['title']}', {len(result['qualities'])} quality options")
        return result
    except yt_dlp.utils.DownloadError as e:
        err_msg = str(e)
        lower_err = err_msg.lower()
        if any(tok in lower_err for tok in ('sign in', 'bot', 'age', 'cookies', 'login')):
            result['error'] = 'YouTube requires verification or sign-in. Please provide YouTube cookies in Advanced Options.'
        else:
            result['error'] = f'Failed to parse YouTube video: {err_msg}'
        return result
    except Exception as e:
        result['error'] = f'Failed to parse YouTube video: {e}'
        return result
    finally:
        if cookie_file and os.path.exists(cookie_file):
            try:
                os.remove(cookie_file)
            except OSError:
                pass


def download_youtube(url, fmt='mp4', quality='720', cookies=None):
    """Download a YouTube video (MP4) or extract audio (MP3) into a temp directory."""
    fmt = (fmt or 'mp4').lower().strip()
    if fmt not in ('mp4', 'mp3'):
        raise ValueError("Unsupported format. Choose 'mp4' or 'mp3'.")

    has_ffmpeg = shutil.which('ffmpeg') is not None
    if fmt == 'mp3' and not has_ffmpeg:
        raise RuntimeError('FFmpeg is required for MP3 conversion.')

    tmp_dir = tempfile.mkdtemp(prefix='ytdl_')
    cookie_file = None
    try:
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
            'outtmpl': os.path.join(tmp_dir, '%(id)s.%(ext)s'),
        }
        js_runtimes = _detect_js_runtimes()
        if js_runtimes:
            ydl_opts['js_runtimes'] = js_runtimes
        if cookies:
            cookie_file = _write_temp_youtube_cookies(cookies)
            ydl_opts['cookiefile'] = cookie_file

        if fmt == 'mp3':
            bitrate = str(quality) if str(quality) in ('320', '192', '128') else '192'
            ydl_opts['format'] = 'bestaudio/best'
            ydl_opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': bitrate,
            }]
        else:
            try:
                height = int(quality)
            except (TypeError, ValueError):
                height = 720
            if height < 144:
                height = 720

            if has_ffmpeg:
                ydl_opts['format'] = (
                    f'bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/'
                    f'bestvideo[height<={height}]+bestaudio/'
                    f'best[height<={height}][ext=mp4]/best[height<={height}]/best'
                )
                ydl_opts['merge_output_format'] = 'mp4'
            else:
                ydl_opts['format'] = f'best[height<={height}][ext=mp4]/best[height<={height}]/best'

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        if not info:
            raise RuntimeError('Failed to download YouTube media.')

        candidates = [
            f for f in os.listdir(tmp_dir)
            if not f.endswith(('.part', '.ytdl')) and f != 'cookies.txt'
        ]
        if not candidates:
            raise RuntimeError('Downloaded file was not found.')

        preferred = [f for f in candidates if f.lower().endswith(f'.{fmt}')]
        chosen_name = preferred[0] if preferred else candidates[0]
        file_path = os.path.join(tmp_dir, chosen_name)

        video_id = info.get('id') or 'youtube'
        title_stem = _sanitize_filename(info.get('title'), video_id)
        actual_ext = os.path.splitext(chosen_name)[1].lstrip('.').lower() or fmt
        download_filename = f"{title_stem}.{actual_ext}"
        media_type = 'audio/mpeg' if actual_ext == 'mp3' else 'video/mp4'

        return file_path, download_filename, media_type, tmp_dir
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    finally:
        if cookie_file and os.path.exists(cookie_file):
            try:
                os.remove(cookie_file)
            except OSError:
                pass


def main():
    urls = [
        "https://www.instagram.com/p/DSFXUE2GC8u/?utm_source=ig_web_copy_link&igsh=NTc4MTIwNjQ2YQ==",
        "https://www.facebook.com/share/p/1Cgn85ERrX/",
        "https://www.threads.com/@jiyih9232/post/DS1QuNAEeto?xmt=AQF00waWvlSH_VgJvRAc1rz9cAjeea0lElL8zX6Ls_mmOw"
    ]
    
    print("--- Starting Scraper Test ---")
    for url in urls:
        if "instagram.com" in url:
            res = parse_instagram(url)
        elif "facebook.com" in url:
            res = parse_facebook(url)
        elif "threads.com" in url or "threads.net" in url:
            res = parse_threads(url)
        else:
            print(f"Unknown URL type: {url}")
            continue
            
        print(json.dumps(res, indent=2))
        print("-" * 30)
        time.sleep(2) # Be nice

if __name__ == "__main__":
    main()
