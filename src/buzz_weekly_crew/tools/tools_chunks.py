def split_text(text, max_chunk_size = 500):
    chunks = []
    current_chunk = ""
    for sentence in text.split("."):
        if len(current_chunk) + len(sentence) < max_chunk_size:
            current_chunk += sentence + "."
        else:
            chunks.append(current_chunk.strip())
            current_chunk = sentence + "."
    if current_chunk:
        chunks.append(current_chunk.strip())
    return chunks

# Function to split text into chunks without breaking sentences
def split_text_into_chunks(text, max_tokens=500):
    chunks = []
    words = text.split()
    current_chunk = ''
    for word in words:
        if len(current_chunk) + len(word) + 1 <= max_tokens:
            if current_chunk == '':
                current_chunk = word
            else:
                current_chunk += ' ' + word
        else:
            chunks.append(current_chunk)
            current_chunk = word
    chunks.append(current_chunk)
    return chunks

def split_paragraphs(text: str) -> list:
    return [p.strip() for p in text.split('\n') if len(p.strip()) > 40]
