import io

class CherryTTS:
    def __init__(self, model_id="ai4bharat/indic-parler-tts"):
        import torch
        from parler_tts import ParlerTTSForConditionalGeneration
        from transformers import AutoTokenizer

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[CherryTTS] Loading model on {self.device}...")
        self.model = ParlerTTSForConditionalGeneration.from_pretrained(
            model_id,
            torch_dtype=torch.float16 if self.device == "cuda" else torch.float32
        ).to(self.device)
        self.tokenizer = AutoTokenizer.from_pretrained(model_id)
        self.desc_tokenizer = AutoTokenizer.from_pretrained(
            self.model.config.text_encoder._name_or_path
        )
        self.sample_rate = self.model.config.sampling_rate
        print("[CherryTTS] Ready.")

    def speak(self, text: str, language: str = "hindi", speaker: str = "Divya") -> bytes:
        import soundfile as sf

        descriptions = {
            "hindi": f"{speaker} speaks Hindi in a natural, warm, friendly and expressive female voice. She speaks clearly at a moderate conversational speed with balanced pitch. The recording is clear and has no background noise.",
            "english": f"{speaker} speaks English in a natural, warm, friendly and expressive female voice. She speaks clearly at a moderate conversational speed with balanced pitch. The recording is clear and has no background noise.",
            "kannada": "Anu speaks Kannada in a natural, warm, friendly and expressive female voice. She speaks clearly at a moderate conversational speed with balanced pitch. The recording is clear and has no background noise.",
            "tamil": "Kavitha speaks Tamil in a natural, warm, friendly and expressive female voice. She speaks clearly at a moderate conversational speed with balanced pitch. The recording is clear and has no background noise.",
            "telugu": "Lalitha speaks Telugu in a natural, warm, friendly and expressive female voice. She speaks clearly at a moderate conversational speed with balanced pitch. The recording is clear and has no background noise.",
        }
        description = descriptions.get(language.lower(), descriptions["hindi"])

        desc_inputs = self.desc_tokenizer(description, return_tensors="pt").to(self.device)
        prompt_inputs = self.tokenizer(text, return_tensors="pt").to(self.device)

        with __import__("torch").inference_mode():
            generation = self.model.generate(
                input_ids=desc_inputs.input_ids,
                attention_mask=desc_inputs.attention_mask,
                prompt_input_ids=prompt_inputs.input_ids,
                prompt_attention_mask=prompt_inputs.attention_mask,
            )
        audio = generation.cpu().numpy().squeeze()

        buffer = io.BytesIO()
        sf.write(buffer, audio, self.sample_rate, format="WAV")
        buffer.seek(0)
        return buffer.read()
