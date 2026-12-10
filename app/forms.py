"""입력 폼과 검증 규칙. 화면(HTML)의 제한은 쉽게 우회되므로 서버에서 다시 검사한다."""
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length, Regexp, ValidationError

from .extensions import db
from .models import User


def _strip(value):
    return value.strip() if isinstance(value, str) else value


# 운영자로 오해할 수 있는 닉네임 (띄어쓰기·대소문자 무시). 관리자 계정의 닉네임은 DB 에서 직접 정한다.
RESERVED_NICKNAMES = {"관리자", "운영자", "운영팀", "버무", "bumu", "레시피믹스", "admin", "administrator", "식품의약품안전처"}


def _strip_lower(value):
    return value.strip().lower() if isinstance(value, str) else value


class RegisterForm(FlaskForm):
    username = StringField("아이디", filters=[_strip_lower], validators=[
        DataRequired("아이디를 입력해 주세요."),
        Regexp(r"^[a-z0-9_]{4,20}$", message="아이디는 영어 소문자·숫자·_(밑줄)로 4~20자예요."),
    ])
    nickname = StringField("닉네임", filters=[_strip], validators=[
        DataRequired("닉네임을 입력해 주세요."),
        Length(2, 12, message="닉네임은 2~12자예요."),
    ])
    password = PasswordField("비밀번호", validators=[
        DataRequired("비밀번호를 입력해 주세요."),
        Length(8, 64, message="비밀번호는 8~64자예요."),
    ])
    password2 = PasswordField("비밀번호 확인", validators=[
        DataRequired("비밀번호를 한 번 더 입력해 주세요."),
        EqualTo("password", message="비밀번호가 서로 달라요."),
    ])
    agree = BooleanField("만 14세 이상이며, 이용약관과 개인정보 처리방침에 동의해요.",
                         validators=[DataRequired("가입하려면 동의가 필요해요.")])
    submit = SubmitField("가입하기")

    def validate_username(self, field):
        if db.session.scalar(db.select(User.id).filter_by(username=field.data)):
            raise ValidationError("이미 사용 중인 아이디예요.")

    def validate_nickname(self, field):
        check_nickname(field.data)


class KakaoSignupForm(FlaskForm):
    """카카오로 처음 온 사람: 닉네임과 약관 동의만 받는다 (아이디·비밀번호 없음)"""
    nickname = StringField("닉네임", filters=[_strip], validators=[
        DataRequired("닉네임을 입력해 주세요."),
        Length(2, 12, message="닉네임은 2~12자예요."),
    ])
    agree = BooleanField("만 14세 이상이며, 이용약관과 개인정보 처리방침에 동의해요.",
                         validators=[DataRequired("가입하려면 동의가 필요해요.")])
    submit = SubmitField("가입하고 시작하기")

    def validate_nickname(self, field):
        check_nickname(field.data)


def check_nickname(nickname, me=None):
    """닉네임 검사 (가입·닉네임 변경 공용): 운영자로 오해할 이름 금지, 다른 사람과 중복 금지 (내 것은 제외)"""
    if "".join(nickname.split()).lower() in RESERVED_NICKNAMES:
        raise ValidationError("쓸 수 없는 닉네임이에요. 다른 닉네임을 골라 주세요.")
    stmt = db.select(User.id).filter_by(nickname=nickname)
    if me is not None:
        stmt = stmt.where(User.id != me.id)
    if db.session.scalar(stmt):
        raise ValidationError("이미 사용 중인 닉네임이에요.")


class LoginForm(FlaskForm):
    username = StringField("아이디", filters=[_strip_lower], validators=[DataRequired("아이디를 입력해 주세요.")])
    password = PasswordField("비밀번호", validators=[DataRequired("비밀번호를 입력해 주세요.")])
    remember = BooleanField("로그인 유지")
    submit = SubmitField("로그인")


# ---------- 계정 설정 (마이페이지) ----------
class NicknameForm(FlaskForm):
    nickname = StringField("새 닉네임", filters=[_strip], validators=[
        DataRequired("닉네임을 입력해 주세요."),
        Length(2, 12, message="닉네임은 2~12자예요."),
    ])
    submit = SubmitField("닉네임 바꾸기")


class PasswordChangeForm(FlaskForm):
    current = PasswordField("지금 비밀번호", validators=[DataRequired("지금 비밀번호를 입력해 주세요.")])
    password = PasswordField("새 비밀번호", validators=[
        DataRequired("새 비밀번호를 입력해 주세요."),
        Length(8, 64, message="비밀번호는 8~64자예요."),
    ])
    password2 = PasswordField("새 비밀번호 확인", validators=[
        DataRequired("새 비밀번호를 한 번 더 입력해 주세요."),
        EqualTo("password", message="새 비밀번호가 서로 달라요."),
    ])
    submit = SubmitField("비밀번호 바꾸기")


class SetPasswordForm(FlaskForm):
    """카카오로 가입해 비밀번호가 없는 회원이 처음 비밀번호를 만들 때 (지금 비밀번호를 묻지 않는다)"""
    password = PasswordField("새 비밀번호", validators=[
        DataRequired("새 비밀번호를 입력해 주세요."),
        Length(8, 64, message="비밀번호는 8~64자예요."),
    ])
    password2 = PasswordField("새 비밀번호 확인", validators=[
        DataRequired("새 비밀번호를 한 번 더 입력해 주세요."),
        EqualTo("password", message="새 비밀번호가 서로 달라요."),
    ])
    submit = SubmitField("비밀번호 만들기")


class DeleteAccountForm(FlaskForm):
    # 비밀번호가 없는 카카오 회원도 있어서 '필수' 검사는 화면 처리(account.delete)에서 한다
    password = PasswordField("비밀번호")
    confirm = BooleanField("내 레시피·후기·사진·즐겨찾기가 모두 지워지고 되돌릴 수 없다는 것을 확인했어요.",
                           validators=[DataRequired("확인란을 체크해 주세요.")])
    submit = SubmitField("회원 탈퇴")
