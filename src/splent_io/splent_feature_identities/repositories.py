from splent_framework.repositories.BaseRepository import BaseRepository

from splent_io.splent_feature_identities.models import ExternalIdentity


class ExternalIdentityRepository(BaseRepository):
    def __init__(self):
        super().__init__(ExternalIdentity)

    def get_by_provider_id(self, provider: str, provider_id) -> ExternalIdentity | None:
        return self.model.query.filter_by(
            provider=provider, provider_id=str(provider_id)
        ).first()

    def get_all_by_user(self, user_id: int) -> list[ExternalIdentity]:
        return self.model.query.filter_by(user_id=user_id).all()

    def get_by_user_and_provider(
        self, user_id: int, provider: str
    ) -> ExternalIdentity | None:
        return self.model.query.filter_by(user_id=user_id, provider=provider).first()
