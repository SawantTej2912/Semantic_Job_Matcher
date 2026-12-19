"""
Custom CSS styles for dark glassmorphism theme.
"""

CUSTOM_CSS = """
<style>
    /* Import Google Fonts */
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap');
    
    /* Global Styles */
    * {
        font-family: 'Inter', sans-serif;
    }
    
    /* Main Background with Gradient */
    .stApp {
        background: linear-gradient(135deg, #0f0c29 0%, #302b63 50%, #24243e 100%);
        background-attachment: fixed;
    }
    
    /* Glass Card Effect */
    .glass-card {
        background: rgba(255, 255, 255, 0.05);
        backdrop-filter: blur(10px);
        -webkit-backdrop-filter: blur(10px);
        border-radius: 20px;
        border: 1px solid rgba(255, 255, 255, 0.1);
        padding: 25px;
        margin: 15px 0;
        box-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.37);
        transition: all 0.3s ease;
    }
    
    .glass-card:hover {
        transform: translateY(-5px);
        box-shadow: 0 12px 40px 0 rgba(0, 0, 0, 0.5);
        border: 1px solid rgba(255, 255, 255, 0.2);
    }
    
    /* Job Card Specific */
    .job-card {
        background: linear-gradient(135deg, rgba(99, 102, 241, 0.1) 0%, rgba(168, 85, 247, 0.1) 100%);
        backdrop-filter: blur(10px);
        border-radius: 15px;
        border: 1px solid rgba(139, 92, 246, 0.3);
        padding: 20px;
        margin: 10px 0;
        box-shadow: 0 4px 20px rgba(139, 92, 246, 0.2);
        transition: all 0.3s ease;
    }
    
    .job-card:hover {
        transform: translateY(-3px);
        box-shadow: 0 8px 30px rgba(139, 92, 246, 0.4);
        border: 1px solid rgba(139, 92, 246, 0.5);
    }
    
    /* Metric Cards */
    .metric-card {
        background: rgba(255, 255, 255, 0.08);
        border-radius: 12px;
        padding: 15px;
        border-left: 4px solid #8b5cf6;
        box-shadow: 0 4px 15px rgba(0, 0, 0, 0.3);
    }
    
    /* Headers */
    h1, h2, h3 {
        color: #ffffff !important;
        font-weight: 600;
        text-shadow: 0 2px 10px rgba(0, 0, 0, 0.3);
    }
    
    h1 {
        font-size: 3rem;
        margin-bottom: 10px;
    }
    
    /* Sidebar Styling */
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #1a1a2e 0%, #16213e 100%);
        border-right: 1px solid rgba(255, 255, 255, 0.1);
    }
    
    [data-testid="stSidebar"] h1, 
    [data-testid="stSidebar"] h2, 
    [data-testid="stSidebar"] h3 {
        color: #ffffff;
    }
    
    /* File Uploader */
    [data-testid="stFileUploader"] {
        background: rgba(255, 255, 255, 0.05);
        border-radius: 15px;
        border: 2px dashed rgba(139, 92, 246, 0.5);
        padding: 20px;
        transition: all 0.3s ease;
    }
    
    [data-testid="stFileUploader"]:hover {
        border-color: rgba(139, 92, 246, 0.8);
        background: rgba(139, 92, 246, 0.1);
    }
    
    /* Buttons */
    .stButton > button {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        color: white;
        border: none;
        border-radius: 10px;
        padding: 12px 30px;
        font-weight: 600;
        font-size: 16px;
        box-shadow: 0 4px 15px rgba(102, 126, 234, 0.4);
        transition: all 0.3s ease;
    }
    
    .stButton > button:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba(102, 126, 234, 0.6);
    }
    
    /* Progress Bars */
    /* progress bars use the theme's primary color (a gradient here also painted the label row) */
    
    /* Expander */
    .streamlit-expanderHeader {
        background: rgba(255, 255, 255, 0.05);
        border-radius: 10px;
        border: 1px solid rgba(255, 255, 255, 0.1);
        color: #ffffff;
        font-weight: 500;
    }
    
    .streamlit-expanderHeader:hover {
        background: rgba(255, 255, 255, 0.08);
        border-color: rgba(139, 92, 246, 0.5);
    }
    
    /* Success/Error Messages */
    .stSuccess {
        background: rgba(16, 185, 129, 0.1);
        border-left: 4px solid #10b981;
        border-radius: 8px;
    }
    
    .stError {
        background: rgba(239, 68, 68, 0.1);
        border-left: 4px solid #ef4444;
        border-radius: 8px;
    }
    
    .stWarning {
        background: rgba(245, 158, 11, 0.1);
        border-left: 4px solid #f59e0b;
        border-radius: 8px;
    }
    
    /* Skill Tags */
    .skill-tag {
        display: inline-block;
        background: rgba(139, 92, 246, 0.2);
        color: #c4b5fd;
        padding: 5px 12px;
        border-radius: 20px;
        margin: 3px;
        font-size: 0.85rem;
        border: 1px solid rgba(139, 92, 246, 0.3);
    }
    
    .skill-tag-missing {
        background: rgba(239, 68, 68, 0.2);
        color: #fca5a5;
        border: 1px solid rgba(239, 68, 68, 0.3);
    }
    
    .skill-tag-matching {
        background: rgba(16, 185, 129, 0.2);
        color: #6ee7b7;
        border: 1px solid rgba(16, 185, 129, 0.3);
    }
    
    /* Similarity Badge */
    .similarity-badge {
        display: inline-block;
        padding: 8px 16px;
        border-radius: 25px;
        font-weight: 600;
        font-size: 1.1rem;
        box-shadow: 0 4px 15px rgba(0, 0, 0, 0.3);
    }
    
    .similarity-high {
        background: linear-gradient(135deg, #10b981 0%, #059669 100%);
        color: white;
    }
    
    .similarity-medium {
        background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
        color: white;
    }
    
    .similarity-low {
        background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
        color: white;
    }
    
    /* Spinner/Loading */
    .stSpinner > div {
        border-top-color: #8b5cf6 !important;
    }
    
    /* Status Container */
    .status-container {
        background: rgba(139, 92, 246, 0.1);
        border-left: 4px solid #8b5cf6;
        border-radius: 8px;
        padding: 15px;
        margin: 10px 0;
    }
    
    /* Glow Effect */
    .glow {
        animation: glow 2s ease-in-out infinite alternate;
    }
    
    @keyframes glow {
        from {
            box-shadow: 0 0 10px rgba(139, 92, 246, 0.5);
        }
        to {
            box-shadow: 0 0 20px rgba(139, 92, 246, 0.8), 0 0 30px rgba(139, 92, 246, 0.6);
        }
    }
    
    /* Hide Streamlit Branding */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    
    /* Custom Scrollbar */
    ::-webkit-scrollbar {
        width: 10px;
    }
    
    ::-webkit-scrollbar-track {
        background: rgba(255, 255, 255, 0.05);
    }
    
    ::-webkit-scrollbar-thumb {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        border-radius: 10px;
    }
    
    ::-webkit-scrollbar-thumb:hover {
        background: linear-gradient(135deg, #764ba2 0%, #667eea 100%);
    }

    /* ---- layout additions (ui-polish) ---- */
    [data-testid="stToolbar"], [data-testid="stDecoration"] {display: none !important;}
    .block-container {padding-top: 2rem; max-width: 1400px;}

    .app-header {text-align: center; padding: 8px 0 18px 0;}
    .app-header h1 {font-size: 2.6rem; margin: 0 0 6px 0;}
    .app-tagline {color: #c4b5fd; font-size: 1.1rem; font-weight: 500; margin: 0;}
    .app-sub {color: #9ca3af; font-size: 0.9rem; margin: 4px 0 0 0;}

    .brand {text-align: center; padding: 8px 0 16px 0;}
    .brand-logo {width: 64px; height: 64px; margin: 0 auto; border-radius: 16px; font-size: 2rem;
                 display: flex; align-items: center; justify-content: center;
                 background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                 box-shadow: 0 6px 16px rgba(102, 126, 234, 0.35);}
    .brand-name {color: #fff; font-weight: 700; font-size: 1.15rem; margin-top: 10px;}
    .brand-sub {color: #a78bfa; font-size: 0.8rem;}

    .status-row {display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;
                 padding: 10px 14px; color: #d1d5db; font-size: 0.9rem;}
    .muted {color: #9ca3af; font-size: 0.8rem; margin-bottom: 4px;}
    .model-line {color: #d1d5db; font-size: 0.82rem; margin-top: 4px; line-height: 1.35;}

    /* match cards: Streamlit bordered containers */
    [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"] > [data-testid="element-container"] .job-header) {
        background: linear-gradient(135deg, rgba(99, 102, 241, 0.10) 0%, rgba(168, 85, 247, 0.08) 100%);
        border: 1px solid rgba(139, 92, 246, 0.30) !important; border-radius: 14px !important;
        box-shadow: 0 4px 18px rgba(139, 92, 246, 0.15); margin-bottom: 14px;}
    .job-header {display: flex; justify-content: space-between; align-items: flex-start; gap: 16px;}
    .job-header-text {min-width: 0;}
    .job-title {color: #fff; font-size: 1.2rem; font-weight: 650; line-height: 1.3;}
    .job-company {color: #a78bfa; font-size: 1rem; font-weight: 500; margin-top: 2px;}
    .job-meta {color: #9ca3af; font-size: 0.85rem; margin-top: 4px;}
    .similarity-badge {white-space: nowrap; flex-shrink: 0;}

    .section-label {color: #9ca3af; font-size: 0.78rem; font-weight: 600; text-transform: uppercase;
                    letter-spacing: 0.04em; margin: 12px 0 4px 0;}
    .skill-row {margin: 4px 0 8px 0; line-height: 2.1;}
    .profile-education {color: #e5e7eb; font-size: 0.95rem;}

    /* secondary buttons (feedback, cancel, refresh) stay small and flat; primary keeps the gradient */
    .stButton > button[kind="secondary"], .stFormSubmitButton > button[kind="secondaryFormSubmit"] {
        background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.15);
        box-shadow: none; padding: 4px 14px; font-size: 0.95rem; font-weight: 500;}
    .stButton > button[kind="secondary"]:hover {background: rgba(139, 92, 246, 0.18); transform: none;}
    [data-testid="stLinkButton"] a {border-radius: 10px; padding: 4px 14px;}
    .stButton > button, .stFormSubmitButton > button {white-space: nowrap;}
    .stFormSubmitButton > button {padding: 6px 18px; width: 100%;}
</style>
"""
