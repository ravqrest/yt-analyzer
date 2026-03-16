from flask import Flask, render_template, request, jsonify
import requests
import os
import re
from datetime import datetime
from collections import Counter

app = Flask(__name__)

# API KEY - Buraya kendi key'ini yaz
API_KEY = 'BURAYA_API_KEYINI_YAZ'

BASE_URL = 'https://www.googleapis.com/youtube/v3'

def extract_video_id(url_or_id):
    """URL veya ID'den video ID çıkar"""
    if not url_or_id:
        return None
    patterns = [
        r'(?:v=|/v/|youtu\.be/)([a-zA-Z0-9_-]{11})',
        r'^([a-zA-Z0-9_-]{11})$'
    ]
    for p in patterns:
        m = re.search(p, url_or_id)
        if m:
            return m.group(1)
    return url_or_id.strip()

def format_duration(duration):
    """ISO 8601 süreyi okunabilir formata çevir"""
    m = re.match(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', duration)
    if not m:
        return duration
    h, mi, s = m.groups()
    parts = []
    if h: parts.append(f"{h} saat")
    if mi: parts.append(f"{mi} dk")
    if s: parts.append(f"{s} sn")
    return ' '.join(parts) or '0 sn'

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/analyze', methods=['POST'])
def analyze():
    """Video detaylı analiz"""
    data = request.json
    video_url = data.get('url', '')
    video_id = extract_video_id(video_url)
    
    if not video_id:
        return jsonify({'error': 'Geçersiz video URL veya ID'}), 400

    # Video bilgileri
    params = {
        'part': 'snippet,statistics,contentDetails,topicDetails',
        'id': video_id,
        'key': API_KEY
    }
    resp = requests.get(f'{BASE_URL}/videos', params=params)
    vdata = resp.json()

    if 'error' in vdata:
        return jsonify({'error': f"API Hatası: {vdata['error']['message']}"}), 400

    if not vdata.get('items'):
        return jsonify({'error': 'Video bulunamadı'}), 404

    item = vdata['items'][0]
    snippet = item['snippet']
    stats = item.get('statistics', {})
    content = item.get('contentDetails', {})

    published = datetime.strptime(snippet['publishedAt'], '%Y-%m-%dT%H:%M:%SZ')
    days_since = max((datetime.utcnow() - published).days, 1)

    view_count = int(stats.get('viewCount', 0))
    like_count = int(stats.get('likeCount', 0))
    comment_count = int(stats.get('commentCount', 0))

    # Kanal bilgisi
    ch_params = {
        'part': 'statistics,snippet,brandingSettings',
        'id': snippet['channelId'],
        'key': API_KEY
    }
    ch_resp = requests.get(f'{BASE_URL}/channels', params=ch_params)
    ch_data = ch_resp.json()
    channel = {}
    if ch_data.get('items'):
        ch = ch_data['items'][0]
        ch_stats = ch.get('statistics', {})
        channel = {
            'name': ch['snippet']['title'],
            'description': ch['snippet'].get('description', '')[:200],
            'thumbnail': ch['snippet']['thumbnails']['default']['url'],
            'subscribers': int(ch_stats.get('subscriberCount', 0)),
            'totalViews': int(ch_stats.get('viewCount', 0)),
            'videoCount': int(ch_stats.get('videoCount', 0)),
            'customUrl': ch['snippet'].get('customUrl', '')
        }

    # Hesaplamalar
    engagement = ((like_count + comment_count) / max(view_count, 1)) * 100
    like_ratio = (like_count / max(view_count, 1)) * 100
    views_per_day = view_count / days_since
    likes_per_view = like_count / max(view_count, 1)

    result = {
        'id': video_id,
        'title': snippet['title'],
        'description': snippet.get('description', ''),
        'channel': snippet['channelTitle'],
        'channelId': snippet['channelId'],
        'channelInfo': channel,
        'thumbnail': snippet['thumbnails'].get('maxres', snippet['thumbnails'].get('high', {})).get('url', ''),
        'publishedAt': snippet['publishedAt'],
        'publishedFormatted': published.strftime('%d %B %Y, %H:%M'),
        'daysSince': days_since,
        'duration': format_duration(content.get('duration', '')),
        'definition': content.get('definition', '').upper(),
        'viewCount': view_count,
        'likeCount': like_count,
        'commentCount': comment_count,
        'engagement': round(engagement, 3),
        'likeRatio': round(like_ratio, 3),
        'viewsPerDay': round(views_per_day),
        'likesPerView': round(likes_per_view, 4),
        'tags': snippet.get('tags', [])[:20],
        'category': snippet.get('categoryId', ''),
        'language': snippet.get('defaultLanguage', snippet.get('defaultAudioLanguage', 'Bilinmiyor'))
    }

    return jsonify(result)

@app.route('/api/comments', methods=['POST'])
def get_comments():
    """Video yorumlarını al"""
    data = request.json
    video_id = extract_video_id(data.get('url', ''))
    sort_by = data.get('sort', 'relevance')  # relevance veya time
    max_results = min(int(data.get('limit', 100)), 100)

    if not video_id:
        return jsonify({'error': 'Geçersiz video ID'}), 400

    all_comments = []
    next_page = None

    # Birden fazla sayfa çek (max 500 yorum)
    for _ in range(5):
        params = {
            'part': 'snippet',
            'videoId': video_id,
            'order': sort_by,
            'maxResults': max_results,
            'textFormat': 'plainText',
            'key': API_KEY
        }
        if next_page:
            params['pageToken'] = next_page

        resp = requests.get(f'{BASE_URL}/commentThreads', params=params)
        cdata = resp.json()

        if 'error' in cdata:
            return jsonify({'error': cdata['error']['message']}), 400

        for item in cdata.get('items', []):
            c = item['snippet']['topLevelComment']['snippet']
            all_comments.append({
                'author': c['authorDisplayName'],
                'authorImage': c.get('authorProfileImageUrl', ''),
                'text': c['textDisplay'],
                'likeCount': c.get('likeCount', 0),
                'publishedAt': c['publishedAt'],
                'replyCount': item['snippet'].get('totalReplyCount', 0)
            })

        next_page = cdata.get('nextPageToken')
        if not next_page:
            break

    # Yorum analizi
    all_text = ' '.join([c['text'] for c in all_comments])
    
    # Kelime frekansı (Türkçe/İngilizce stop words filtrele)
    stop_words = {'bir', 'bu', 've', 'de', 'da', 'için', 'ile', 'çok', 'var', 'ben',
                  'sen', 'biz', 'siz', 'ama', 'ki', 'ne', 'the', 'and', 'is', 'in',
                  'to', 'of', 'a', 'that', 'it', 'for', 'you', 'was', 'on', 'are',
                  'this', 'with', 'be', 'at', 'have', 'from', 'or', 'an', 'not',
                  'but', 'what', 'all', 'were', 'we', 'when', 'your', 'can', 'had',
                  'i', 'my', 'me', 'so', 'if', 'his', 'her', 'do', 'has', 'he',
                  'she', 'they', 'been', 'will', 'no', 'more', 'ya', 'o', 'mi',
                  'mu', 'mı', 'olarak', 'gibi', 'daha', 'en', 'her', 'olan', 'kadar'}

    words = re.findall(r'\b[a-zA-ZçğıöşüÇĞİÖŞÜ]{3,}\b', all_text.lower())
    filtered = [w for w in words if w not in stop_words]
    word_freq = Counter(filtered).most_common(30)

    # En beğenilen yorumlar
    top_liked = sorted(all_comments, key=lambda x: x['likeCount'], reverse=True)[:10]

    # En çok yanıt alan
    top_replied = sorted(all_comments, key=lambda x: x['replyCount'], reverse=True)[:10]

    return jsonify({
        'total': len(all_comments),
        'comments': all_comments,
        'topLiked': top_liked,
        'topReplied': top_replied,
        'wordFrequency': [{'word': w, 'count': c} for w, c in word_freq],
        'avgLikes': round(sum(c['likeCount'] for c in all_comments) / max(len(all_comments), 1), 1)
    })

@app.route('/api/comments/search', methods=['POST'])
def search_comments():
    """Yorumlarda arama"""
    data = request.json
    video_id = extract_video_id(data.get('url', ''))
    query = data.get('query', '').lower()

    if not video_id or not query:
        return jsonify({'error': 'Video ID ve arama terimi gerekli'}), 400

    all_comments = []
    next_page = None

    for _ in range(5):
        params = {
            'part': 'snippet',
            'videoId': video_id,
            'maxResults': 100,
            'textFormat': 'plainText',
            'key': API_KEY
        }
        if next_page:
            params['pageToken'] = next_page

        resp = requests.get(f'{BASE_URL}/commentThreads', params=params)
        cdata = resp.json()

        if 'error' in cdata:
            return jsonify({'error': cdata['error']['message']}), 400

        for item in cdata.get('items', []):
            c = item['snippet']['topLevelComment']['snippet']
            if query in c['textDisplay'].lower():
                all_comments.append({
                    'author': c['authorDisplayName'],
                    'authorImage': c.get('authorProfileImageUrl', ''),
                    'text': c['textDisplay'],
                    'likeCount': c.get('likeCount', 0),
                    'publishedAt': c['publishedAt'],
                    'replyCount': item['snippet'].get('totalReplyCount', 0)
                })

        next_page = cdata.get('nextPageToken')
        if not next_page:
            break

    return jsonify({
        'query': query,
        'found': len(all_comments),
        'comments': all_comments
    })

@app.route('/api/transcript', methods=['POST'])
def get_transcript():
    """Video altyazılarını al"""
    data = request.json
    video_id = extract_video_id(data.get('url', ''))
    lang = data.get('lang', 'tr')

    if not video_id:
        return jsonify({'error': 'Geçersiz video ID'}), 400

    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        
        try:
            transcript = YouTubeTranscriptApi.get_transcript(video_id, languages=[lang, 'en'])
        except:
            try:
                transcript = YouTubeTranscriptApi.get_transcript(video_id)
            except:
                return jsonify({'error': 'Bu video için altyazı bulunamadı', 'transcript': [], 'fullText': ''})

        full_text = ' '.join([t['text'] for t in transcript])

        return jsonify({
            'transcript': transcript,
            'fullText': full_text,
            'wordCount': len(full_text.split()),
            'duration': round(transcript[-1]['start'] + transcript[-1]['duration']) if transcript else 0
        })

    except ImportError:
        return jsonify({'error': 'youtube-transcript-api yüklü değil. pip install youtube-transcript-api'})
    except Exception as e:
        return jsonify({'error': str(e), 'transcript': [], 'fullText': ''})

if __name__ == '__main__':
    if API_KEY == 'BURAYA_API_KEYINI_YAZ':
        print("=" * 50)
        print("UYARI: app.py icindeki API_KEY'i degistir!")
        print("API_KEY = 'senin_gercek_keyin'")
        print("=" * 50)
    app.run(debug=True, port=5002)
